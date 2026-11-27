"""Fixed, read-only provider transport for the owner's personal gallery signals."""

import json
import time
from collections import Counter
from collections.abc import Callable, Sequence
from enum import Enum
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
TraitProcedure = Literal["tag.getVotableTags", "user.getCreator", "image.getResources", "image.get"]
Cursor = str | int
ReactionRow = tuple[int, int, str | None, frozenset[str]]
ReactionPage = tuple[list[ReactionRow], Cursor | None]


class OptionalTrait(Enum):
    MISSING = "missing"


def _missing_trait(raw: object, procedure: TraitProcedure) -> bool:
    if not isinstance(raw, dict) or "result" in raw:
        return False
    error = raw.get("error")
    detail = error.get("json") if isinstance(error, dict) else None
    values = detail.get("data") if isinstance(detail, dict) else None
    return (
        isinstance(values, dict)
        and values.get("code") == "NOT_FOUND"
        and type(values.get("httpStatus")) is int
        and values["httpStatus"] == 404
        and values.get("path") == procedure
    )


class SocialError(RuntimeError):
    def __init__(self, reason: str, retry: float = 15, *, rate_limited: bool = False):
        super().__init__(reason)
        self.retry = retry
        self.rate_limited = rate_limited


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


def reaction_page(value: object, owner: int) -> ReactionPage:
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
                frozenset(viewer_reactions),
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

    def _wire(
        self,
        path: str,
        params: dict[str, str],
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
        *,
        body_limit: int = MAX_BODY,
        post_data: dict[str, object] | None = None,
        public_version: int | None = None,
        optional_not_found: TraitProcedure | None = None,
    ) -> object:
        if stop.is_set() or time.monotonic() >= deadline:
            raise SocialError("request-budget")
        if not allowed():
            raise SocialError("account-unavailable")
        credential = self.credential()
        if credential is None or credential[0] != owner:
            raise SocialError("account-unavailable")
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if public_version is None:
            headers["Authorization"] = "Bearer " + credential[1]
            url = ROOT + path
        else:
            url = f"https://civitai.red/api/v1/model-versions/{public_version}"
        try:
            with (
                httpx.Client(
                    timeout=httpx.Timeout(5, connect=3),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.engine,
                ) as wire,
                wire.stream(
                    "GET" if post_data is None else "POST",
                    url,
                    params=params,
                    headers=headers,
                    json=post_data,
                ) as response,
            ):
                if response.status_code == 429 or response.status_code >= 500:
                    raise SocialError(
                        "provider-busy",
                        max(15, retry_after(response.headers.get("Retry-After"), time.time())),
                        rate_limited=response.status_code == 429,
                    )
                if response.status_code in (401, 403):
                    raise SocialError("account-unavailable")
                missing_envelope = response.status_code == 404 and optional_not_found is not None
                if (
                    response.status_code
                    not in ((200, 207) if params.get("batch") == "1" else (200,))
                    and not missing_envelope
                    or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise SocialError("provider-response")
                body = bytearray()
                for part in response.iter_bytes(chunk_size=8192):
                    if (
                        stop.is_set()
                        or time.monotonic() >= deadline
                        or len(body) + len(part) > body_limit
                    ):
                        raise SocialError("request-budget")
                    body.extend(part)
                decoded = json.loads(body)
                if missing_envelope and (
                    not isinstance(decoded, list)
                    or optional_not_found is None
                    or not any(_missing_trait(item, optional_not_found) for item in decoded)
                ):
                    raise SocialError("provider-response")
                return decoded
        except httpx.HTTPError, ValueError, RecursionError:
            raise SocialError("provider-unavailable") from None

    def public_model_version(
        self,
        version: int,
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> object:
        if bounded_int(version) is None or stop.wait(0.15):
            raise SocialError("request-budget")
        return self._wire(
            "", {}, owner, stop, deadline, allowed, body_limit=192 * 1024, public_version=version
        )

    @staticmethod
    def _extract(decoded: object, *, cursor: bool = False, optional: bool = False) -> object:
        if not isinstance(decoded, dict):
            raise SocialError("provider-shape")
        if "error" in decoded:
            error = decoded["error"]
            value = error.get("json") if isinstance(error, dict) else None
            detail = value.get("data") if isinstance(value, dict) else None
            code = detail.get("code") if isinstance(detail, dict) else None
            if optional and code == "NOT_FOUND":
                return None
            if code == "TOO_MANY_REQUESTS":
                raise SocialError("provider-busy", 60)
            raise SocialError("provider-response")
        result = decoded.get("result")
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, dict) or "json" not in data:
            raise SocialError("provider-shape")
        value = data["json"]
        meta = data.get("meta")
        annotations = meta.get("values") if isinstance(meta, dict) else None
        if (
            cursor
            and isinstance(value, dict)
            and "nextCursor" not in value
            and isinstance(annotations, dict)
            and annotations.get("nextCursor") == ["undefined"]
        ):
            return {**value, "nextCursor": None}
        return value

    def content_controls(
        self,
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> object:
        return self._extract(
            self._wire(
                "hiddenPreferences.getHidden",
                {},
                owner,
                stop,
                deadline,
                allowed,
                body_limit=16 * 1024 * 1024,
            )
        )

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
        params = {} if payload is None else {"input": json.dumps({"json": payload})}
        value = self._wire(procedure, params, owner, stop, deadline, allowed)
        return self._extract(value, cursor=procedure == "image.getInfinite")

    def trait_batch(
        self,
        procedure: TraitProcedure,
        ids: tuple[int, ...],
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
        *,
        typed_missing: bool = False,
    ) -> list[object]:
        if (
            procedure
            not in ("tag.getVotableTags", "user.getCreator", "image.getResources", "image.get")
            or not 1 <= len(ids) <= 12
        ):
            raise SocialError("unknown-operation")
        if any(bounded_int(ident) is None for ident in ids) or stop.wait(0.15):
            raise SocialError("request-budget")
        if typed_missing and procedure != "tag.getVotableTags":
            raise SocialError("unknown-operation")
        return self._trait_inputs(
            procedure,
            tuple(
                {"id": ident, **({"type": "image"} if procedure == "tag.getVotableTags" else {})}
                for ident in ids
            ),
            owner,
            stop,
            deadline,
            allowed,
            typed_missing=typed_missing,
        )

    def creator_profiles(
        self,
        names: tuple[str, ...],
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> list[object]:
        if (
            not 1 <= len(names) <= 12
            or any(not bounded_text(name, 200) for name in names)
            or stop.wait(0.15)
        ):
            raise SocialError("request-budget")
        return self._trait_inputs(
            "user.getCreator",
            tuple({"username": name} for name in names),
            owner,
            stop,
            deadline,
            allowed,
        )

    def _trait_inputs(
        self,
        procedure: TraitProcedure,
        inputs: tuple[dict[str, object], ...],
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
        *,
        typed_missing: bool = False,
    ) -> list[object]:
        payload = {str(index): {"json": entry} for index, entry in enumerate(inputs)}
        params = {"batch": "1", "input": json.dumps(payload, separators=(",", ":"))}
        path = ",".join([procedure] * len(inputs))
        values = self._wire(
            path,
            params,
            owner,
            stop,
            deadline,
            allowed,
            optional_not_found=procedure
            if procedure in ("tag.getVotableTags", "image.get")
            else None,
        )
        if not isinstance(values, list) or len(values) != len(inputs):
            raise SocialError("provider-shape")
        if typed_missing:
            result = [
                OptionalTrait.MISSING if _missing_trait(value, procedure) else self._extract(value)
                for value in values
            ]
            if any(value is None for value in result):
                raise SocialError("provider-shape")
            return result
        return [self._extract(value, optional=True) for value in values]

    def taste_listing(
        self,
        payload: dict[str, object],
        owner: int,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> object:
        if stop.wait(0.15):
            raise SocialError("request-budget")
        return self._read("image.getInfinite", payload, owner, stop, deadline, allowed)

    def collect(
        self,
        owner: int,
        stop: Event,
        allowed: Callable[[], bool],
        record_counts: Callable[[dict[int, int]], object] | None = None,
        record_profile: Callable[[dict[int, str], dict[str, int], dict[int, int]], object]
        | None = None,
        *,
        saved: Sequence[ReactionPage] = (),
        record_page: Callable[[int, ReactionPage, int, int], None] | None = None,
    ) -> tuple[frozenset[int], frozenset[int], frozenset[str], int]:
        deadline = time.monotonic() + 180
        followed = self.following_snapshot(owner, stop, deadline, allowed)
        observed: dict[int, ReactionRow] = {}
        cursors: set[str] = set()
        cursor: Cursor | None = None
        stagnant = 0
        for index in range(MAX_PAGES):
            resumed = index < len(saved)
            if resumed:
                page = saved[index]
            else:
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
                page = reaction_page(
                    self._read("image.getInfinite", payload, owner, stop, deadline, allowed),
                    owner,
                )
            rows, cursor = page
            before = len(observed)
            for row in rows:
                image, creator, _, _ = row
                prior = observed.get(image)
                if prior is not None and prior[1] != creator:
                    raise SocialError("provider-shape")
                # A later overlapping page can replace the viewer's reactions.
                # Keep one complete observation instead of accumulating old types.
                observed[image] = row
            if cursor is not None:
                stagnant = stagnant + 1 if len(observed) == before else 0
                token = str(cursor)
                if token in cursors or stagnant >= 3:
                    raise SocialError("provider-cursor")
                if index + 1 == MAX_PAGES:
                    raise SocialError("profile-page-cap")
                cursors.add(token)
            if not resumed and record_page is not None:
                if stop.is_set() or not allowed():
                    raise SocialError("account-unavailable")
                grant = self.credential()
                if grant is None or grant[0] != owner:
                    raise SocialError("account-unavailable")
                record_page(index + 1, page, len(observed), len(followed))
            if cursor is None:
                positive: Counter[int] = Counter()
                names: set[str] = set()
                display_names: dict[int, str] = {}
                totals: Counter[str] = Counter()
                activity: Counter[int] = Counter()
                for _, creator, name, reactions in observed.values():
                    if not reactions.isdisjoint(POSITIVE_REACTIONS):
                        positive[creator] += 1
                        if name is not None:
                            names.add(name.casefold())
                    if record_profile is not None:
                        if name is not None:
                            display_names.setdefault(creator, name)
                        totals.update(reactions)
                        activity[creator] += 1
                if record_counts is not None:
                    record_counts(dict(positive))
                if record_profile is not None:
                    record_profile(display_names, dict(totals), dict(activity))
                return followed, frozenset(positive), frozenset(names), len(observed)
        raise SocialError("request-budget")

    def following_snapshot(
        self, owner: int, stop: Event, deadline: float, allowed: Callable[[], bool]
    ) -> frozenset[int]:
        return following(self._read("user.getFollowingUsers", None, owner, stop, deadline, allowed))
