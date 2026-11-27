"""Explicit desired-state follow and reaction actions with no automatic write retry."""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from .social_gateway import SocialError

Reaction = Literal["Like", "Dislike", "Laugh", "Cry", "Heart"]
ActionKind = Literal["follow", "reaction"]


class ActionRejected(ValueError):
    pass


class ActionUncertain(RuntimeError):
    pass


class ActionCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    kind: ActionKind
    desired: bool
    reaction: Reaction | None = None


@dataclass(frozen=True)
class Target:
    artwork: int
    creator: int | None
    follow_allowed: bool = True


class ActionTransport(Protocol):
    def followed_creators(self, owner: int, allowed: Callable[[], bool]) -> frozenset[int]: ...

    def action_totals(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        allowed: Callable[[], bool],
    ) -> dict[str, int]: ...

    def action_read(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        allowed: Callable[[], bool],
    ) -> tuple[bool | None, frozenset[str]]: ...

    def action_toggle(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        command: ActionCommand,
        allowed: Callable[[], bool],
    ) -> None: ...


class GalleryActions:
    def __init__(self, wire: ActionTransport, clock: Callable[[], float] = time.monotonic):
        self.wire = wire
        self.clock = clock
        self.lock = Lock()
        self.rate = Lock()
        self.reads: deque[float] = deque()
        self.changes: deque[float] = deque()
        self.follow_cache: dict[int, tuple[float, frozenset[int] | None]] = {}

    def follow_projection(
        self,
        owner: int,
        creators: frozenset[int],
        allowed: Callable[[], bool],
    ) -> dict[int, bool]:
        scoped = creators - {owner}
        if not scoped or len(scoped) > 12 or not allowed() or not self.lock.acquire(blocking=False):
            return {}
        try:
            now = self.clock()
            cached = self.follow_cache.get(owner)
            if cached is not None and now < cached[0]:
                members = cached[1]
            else:
                try:
                    self._reserve(self.reads, 14)
                    members = self.wire.followed_creators(owner, allowed)
                except ActionRejected, SocialError:
                    members = None
                self.follow_cache.pop(owner, None)
                self.follow_cache[owner] = (
                    self.clock() + (60 if members is not None else 5),
                    members,
                )
                if len(self.follow_cache) > 4:
                    self.follow_cache.pop(next(iter(self.follow_cache)))
            return (
                {creator: creator in members for creator in scoped}
                if members is not None and allowed()
                else {}
            )
        finally:
            self.lock.release()

    def _reserve(self, events: deque[float], cap: int) -> None:
        with self.rate:
            stamp = self.clock()
            while events and events[0] <= stamp - 10:
                events.popleft()
            if len(events) >= cap:
                raise ActionRejected("Account actions are temporarily busy.")
            events.append(stamp)

    @staticmethod
    def _result(
        values: tuple[bool | None, frozenset[str]],
        changed: bool = False,
    ) -> dict[str, object]:
        return {"following": values[0], "reactions": sorted(values[1]), "changed": changed}

    def _confirmed(
        self,
        owner: int,
        target: Target,
        values: tuple[bool | None, frozenset[str]],
        allowed: Callable[[], bool],
        *,
        changed: bool = False,
        totals: bool = False,
    ) -> dict[str, object]:
        result = self._result(values, changed)
        if totals:
            try:
                counts = self.wire.action_totals(owner, target.artwork, target.creator, allowed)
                if counts:
                    result["stats"] = counts
            except SocialError:
                # Selection is confirmed. Do not guess counts or replay a write.
                pass
        return result

    def status(
        self,
        owner: int,
        target: Target,
        allowed: Callable[[], bool],
        *,
        confirm_totals: bool = False,
    ) -> dict[str, object]:
        self._reserve(self.reads, 14)
        if not self.lock.acquire(blocking=False):
            raise ActionRejected("Another account action is in progress.")
        try:
            state = self.wire.action_read(
                owner,
                target.artwork,
                target.creator if target.follow_allowed else None,
                allowed,
            )
            return self._confirmed(owner, target, state, allowed, totals=confirm_totals)
        finally:
            self.lock.release()

    def apply(
        self,
        owner: int,
        target: Target,
        request: ActionCommand,
        allowed: Callable[[], bool],
        *,
        confirm_totals: bool = False,
    ) -> dict[str, object]:
        if request.kind == "follow" and (
            not target.follow_allowed
            or request.reaction is not None
            or target.creator is None
            or target.creator == owner
        ):
            raise ActionRejected("Following is unavailable for this creator.")
        if request.kind == "reaction" and request.reaction is None:
            raise ActionRejected("Choose a reaction.")
        self._reserve(self.changes, 6)
        if not self.lock.acquire(blocking=False):
            raise ActionRejected("Another account action is in progress.")

        try:
            totals = confirm_totals and request.kind == "reaction"
            read_creator = target.creator if target.follow_allowed else None
            state = self.wire.action_read(owner, target.artwork, read_creator, allowed)
            current = state[0] if request.kind == "follow" else request.reaction in state[1]
            if current is None or not allowed():
                raise ActionRejected("Account action is no longer allowed.")
            if current == request.desired:
                return self._confirmed(owner, target, state, allowed, totals=totals)
            try:
                if request.kind == "follow":
                    self.follow_cache.pop(owner, None)
                self.wire.action_toggle(owner, target.artwork, target.creator, request, allowed)
                result = self.wire.action_read(owner, target.artwork, read_creator, allowed)
            except SocialError as error:
                raise ActionUncertain(
                    "Could not confirm the result. Reload account actions."
                ) from error
            current = result[0] if request.kind == "follow" else request.reaction in result[1]
            if current != request.desired:
                raise ActionUncertain("Could not confirm the result. Reload account actions.")
            return self._confirmed(owner, target, result, allowed, changed=True, totals=totals)
        finally:
            self.lock.release()
