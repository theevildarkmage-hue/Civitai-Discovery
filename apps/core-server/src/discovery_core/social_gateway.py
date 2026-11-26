"""Fixed, read-only provider transport for the owner's personal gallery signals."""

import json
import time
from collections.abc import Callable
from threading import Event
from typing import Literal

import httpx

from .archive import LEVELS
from .civitai_gateway import bounded_int, bounded_text, retry_after

ROOT = "https://civitai.red/api/trpc/"
MAX_BODY = 2 * 1024 * 1024
PAGE_SIZE = 100
MAX_PAGES = 500
POSITIVE_REACTIONS = frozenset({"Like", "Heart", "Laugh", "Cry"})
REACTIONS = ("Like", "Dislike", "Heart", "Laugh", "Cry")
Procedure = Literal["user.getFollowingUsers", "image.getInfinite"]
Cursor = str | int


class SocialError(RuntimeError):
    def __init__(self, reason: str, retry: float = 15):
        super().__init__(reason)
        self.retry = retry


def following(value: object) -> frozenset[int]:
    if isinstance(value, dict):
        keys = [k for k in ("items", "users", "following") if k in value]
        if len(keys) != 1:
            raise SocialError("provider-shape")
        value = value[keys[0]]
    if not isinstance(value, list) or len(value) > 50_000:
        raise SocialError("provider-shape")
    members = set()
    for entry in value:
        ident = bounded_int(entry.get("id") if isinstance(entry, dict) else entry)
        if ident is None:
            raise SocialError("provider-shape")
        members.add(ident)
    return frozenset(members)


def reaction_page(
    value: object, owner: int
) -> tuple[list[tuple[int, int, str | None, bool]], Cursor | None]:
    if not isinstance(value, dict) or not isinstance(items := value.get("items"), list):
        raise SocialError("provider-shape")
    if len(items) > PAGE_SIZE or "nextCursor" not in value:
        raise SocialError("provider-shape")
    cursor = value["nextCursor"]
    if (
        cursor is not None
        and bounded_int(cursor, zero=True) is None
        and bounded_text(cursor, 1024) is None
    ):
        raise SocialError("provider-cursor")
    result = []
    for item in items:
        if (
            not isinstance(item, dict)
            or (ident := bounded_int(item.get("id"))) is None
            or not isinstance(author := item.get("user"), dict)
            or (creator := bounded_int(author.get("id"))) is None
            or not isinstance(reactions := item.get("reactions"), list)
            or len(reactions) > 32
        ):
            raise SocialError("provider-shape")
        viewer_reactions = {
            reacted
            for row in reactions
            if isinstance(row, dict)
            and ("userId" not in row or type(row["userId"]) is int and row["userId"] == owner)
            and isinstance(reacted := row.get("reaction"), str)
            and reacted in REACTIONS
        }
        if not viewer_reactions:
            raise SocialError("provider-shape")
        result.append(
            (
                ident,
                creator,
                bounded_text(author.get("username"), 200),
                not viewer_reactions.isdisjoint(POSITIVE_REACTIONS),
            )
        )
    return result, cursor


class SocialGateway:
    def __init__(
        self,
        credential: Callable[[], tuple[int, str] | None],
        engine: httpx.BaseTransport | None = None,
    ):
        self.credential = credential
        self.engine = engine

    def _read(
        self,
        procedure: Procedure,
        payload: dict[str, object] | None,
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> object:
        if procedure not in ("user.getFollowingUsers", "image.getInfinite"):
            raise SocialError("unknown-operation")
        if stop.is_set() or time.monotonic() >= deadline:
            raise SocialError("request-budget")
        if not allowed():
            raise SocialError("account-unavailable")
        credential = self.credential()
        if credential is None or credential[0] != owner:
            raise SocialError("account-unavailable")
        params = {} if payload is None else {"input": json.dumps({"json": payload})}
        headers = {
            "Authorization": "Bearer " + credential[1],
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        try:
            with (
                httpx.Client(
                    timeout=httpx.Timeout(5, connect=3),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.engine,
                ) as wire,
                wire.stream("GET", ROOT + procedure, params=params, headers=headers) as response,
            ):
                if response.status_code == 429 or response.status_code >= 500:
                    raise SocialError(
                        "provider-busy",
                        max(15, retry_after(response.headers.get("Retry-After"), time.time())),
                    )
                if response.status_code in (401, 403):
                    raise SocialError("account-unavailable")
                if (
                    response.status_code != 200
                    or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise SocialError("provider-response")
                body = bytearray()
                for part in response.iter_bytes(chunk_size=8192):
                    if (
                        stop.is_set()
                        or time.monotonic() >= deadline
                        or len(body) + len(part) > MAX_BODY
                    ):
                        raise SocialError("request-budget")
                    body.extend(part)
                decoded = json.loads(body)
                if not isinstance(decoded, dict) or "error" in decoded:
                    raise SocialError("provider-response")
                result = decoded.get("result")
                data = result.get("data") if isinstance(result, dict) else None
                if not isinstance(data, dict) or "json" not in data:
                    raise SocialError("provider-shape")
                value = data["json"]
                meta = data.get("meta")
                annotations = meta.get("values") if isinstance(meta, dict) else None
                if (
                    procedure == "image.getInfinite"
                    and isinstance(value, dict)
                    and "nextCursor" not in value
                    and isinstance(annotations, dict)
                    and annotations.get("nextCursor") == ["undefined"]
                ):
                    return {**value, "nextCursor": None}
                return value
        except httpx.HTTPError, ValueError, RecursionError:
            raise SocialError("provider-unavailable") from None

    def collect(
        self, owner: int, stop: Event, allowed: Callable[[], bool]
    ) -> tuple[frozenset[int], frozenset[int], frozenset[str], int]:
        deadline = time.monotonic() + 180
        followed = following(
            self._read("user.getFollowingUsers", None, owner, stop, deadline, allowed)
        )
        images: dict[int, int] = {}
        authors: set[int] = set()
        names: set[str] = set()
        cursors: set[str] = set()
        cursor: Cursor | None = None
        stagnant = 0
        for _ in range(MAX_PAGES):
            if stop.wait(0.15):
                raise SocialError("request-budget")
            payload: dict[str, object] = {
                "limit": PAGE_SIZE,
                "period": "AllTime",
                "sort": "Newest",
                "reactions": REACTIONS,
                "browsingLevel": sum(LEVELS.values()),
            }
            if cursor is not None:
                payload["cursor"] = cursor
            rows, cursor = reaction_page(
                self._read("image.getInfinite", payload, owner, stop, deadline, allowed), owner
            )
            before = len(images)
            for image, creator, name, positive in rows:
                if images.setdefault(image, creator) != creator:
                    raise SocialError("provider-shape")
                if positive:
                    authors.add(creator)
                    if name is not None:
                        names.add(name.casefold())
            if cursor is None:
                return followed, frozenset(authors), frozenset(names), len(images)
            stagnant = stagnant + 1 if len(images) == before else 0
            token = str(cursor)
            if token in cursors or stagnant >= 3:
                raise SocialError("provider-cursor")
            cursors.add(token)
        raise SocialError("request-budget")
