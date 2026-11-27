"""Fixed, owner-scoped artwork collection reads and explicit saves."""

import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event, Lock

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .civitai_gateway import bounded_int, bounded_text
from .gallery_actions import ActionRejected, ActionUncertain
from .identity_models import CivitaiPermission
from .social_gateway import SocialError, SocialGateway

MAX_COLLECTIONS = 500
Allowed = Callable[[], bool]
Credential = Callable[[int, CivitaiPermission], tuple[int, str] | None]


class CollectionGrantRequired(ValueError):
    pass


class CollectionSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    collection: int = Field(gt=0, le=2**53 - 1)


@dataclass(frozen=True)
class CollectionTarget:
    id: int
    name: str
    owner: int
    visibility: str | None


class CollectionWire(SocialGateway):
    def writable(self, owner: int, allowed: Allowed) -> dict[int, CollectionTarget]:
        payload = {
            "permissions": ["ADD", "ADD_REVIEW"],
            "type": "Image",
            "includeActiveContests": False,
        }
        result = self._extract(
            self._wire(
                "collection.getAllUser",
                {"input": json.dumps({"json": payload})},
                owner,
                Event(),
                time.monotonic() + 5,
                allowed,
            )
        )
        if not isinstance(result, list) or len(result) > MAX_COLLECTIONS:
            raise SocialError("collection-shape")
        targets: dict[int, CollectionTarget] = {}
        for row in result:
            if not isinstance(row, dict) or bounded_int(row.get("userId")) != owner:
                continue
            ident = bounded_int(row.get("id"))
            if ident is None or ident in targets:
                raise SocialError("collection-shape")
            name = bounded_text(row.get("name"), 200) or "Untitled collection"
            visibility = bounded_text(row.get("read"), 32)
            targets[ident] = CollectionTarget(ident, name, owner, visibility)
        return targets

    def save(self, owner: int, artwork: int, target: CollectionTarget, allowed: Allowed) -> None:
        if target.owner != owner:
            raise SocialError("account-unavailable")
        chosen: dict[str, object] = {"collectionId": target.id, "userId": owner}
        if target.visibility:
            chosen["read"] = target.visibility
        result = self._extract(
            self._wire(
                "collection.saveItem",
                {},
                owner,
                Event(),
                time.monotonic() + 5,
                allowed,
                body_limit=65_536,
                post_data={
                    "json": {
                        "type": "Image",
                        "imageId": artwork,
                        "collections": [chosen],
                        "removeFromCollectionIds": [],
                    }
                },
            )
        )
        if result is False or isinstance(result, dict) and result.get("success") is False:
            raise SocialError("collection-not-confirmed")


class ArtworkCollections:
    def __init__(
        self,
        credential: Credential,
        engine: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.credential = credential
        self.engine = engine
        self.clock = clock
        self.stream = Lock()
        self.rate = Lock()
        self.events: deque[float] = deque()

    def _reserve(self) -> None:
        with self.rate:
            now = self.clock()
            while self.events and self.events[0] <= now - 10:
                self.events.popleft()
            if len(self.events) >= 10:
                raise ActionRejected("Collection actions are temporarily busy.")
            self.events.append(now)

    def _wire(self, owner: int, permission: CivitaiPermission, allowed: Allowed) -> CollectionWire:
        def current_credential() -> tuple[int, str] | None:
            grant = self.credential(owner, permission)
            return grant if grant is not None and allowed() else None

        return CollectionWire(current_credential, self.engine)

    def list(self, owner: int, allowed: Allowed) -> list[dict[str, object]]:
        self._reserve()
        if not self.stream.acquire(blocking=False):
            raise ActionRejected("Another collection action is in progress.")
        try:
            available = self._wire(owner, "collections_read", allowed).writable(owner, allowed)
            if not allowed():
                raise ActionRejected("Collection access is no longer allowed.")
            return [{"id": item.id, "name": item.name} for item in available.values()]
        finally:
            self.stream.release()

    def add(self, owner: int, artwork: int, collection: int, allowed: Allowed) -> dict[str, object]:
        self._reserve()
        if not self.stream.acquire(blocking=False):
            raise ActionRejected("Another collection action is in progress.")
        try:
            available = self._wire(owner, "collections_read", allowed).writable(owner, allowed)
            target = available.get(collection)
            if (
                target is None
                or not allowed()
                or self.credential(owner, "collections_write") is None
            ):
                raise ActionRejected("That collection or artwork is no longer available.")
            try:
                self._wire(owner, "collections_write", allowed).save(
                    owner, artwork, target, allowed
                )
            except SocialError as error:
                raise ActionUncertain(
                    "Could not confirm the save. Check the collection on Civitai."
                ) from error
            if not allowed():
                raise ActionUncertain(
                    "Could not confirm the save. Check the collection on Civitai."
                )
            return {"collectionName": target.name, "added": True}
        finally:
            self.stream.release()
