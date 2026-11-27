"""Bounded, scoped creator and artwork decoration, separate from the archive index."""

import sqlite3
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import BoundedSemaphore, Event, Lock

from .account_avatar import profile_picture
from .civitai_gateway import bounded_int
from .follower_counts import CREATOR_TTL, RETRY_TTL, FollowerCounts, follower_count
from .gallery_taste import EMERGING_FOLLOWERS
from .social_gateway import REACTIONS, SocialError, SocialGateway

MAX_ARTWORKS = 12
COUNT_KEYS = ("likeCount", "heartCount", "laughCount", "cryCount")
CACHE_LIMIT = 2048
CardTarget = tuple[int, str, int | None]
CreatorKey = tuple[int, str, int | None]


@dataclass(frozen=True)
class CreatorCardMetadata:
    ident: int
    followers: int | None
    avatar: str | None


@dataclass(frozen=True)
class AvatarCache:
    next_attempt: float
    ident: int | None
    source: str | None


def creator_metadata(value: object, name: str, expected: int | None) -> CreatorCardMetadata | None:
    if not isinstance(value, dict) or (ident := bounded_int(value.get("id"))) is None:
        return None
    if expected is not None and ident != expected:
        return None
    reported = value.get("username")
    if not isinstance(reported, str) or reported.casefold() != name.casefold():
        return None
    return CreatorCardMetadata(ident, follower_count(value, ident), profile_picture(value, ident))


def artwork_totals(value: object) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    totals = {
        key: count
        for key in COUNT_KEYS
        if (count := bounded_int(value.get(key + "AllTime"), zero=True)) is not None
    }
    total = bounded_int(value.get("reactionCountAllTime", value.get("reactionCount")), zero=True)
    if total is not None:
        totals["reactionCount"] = total
    return totals


def artwork_metadata(value: object, artwork: int, owner: int) -> dict[str, object] | None:
    if not isinstance(value, dict) or bounded_int(value.get("id")) != artwork:
        return None
    out: dict[str, object] = {}
    counts = artwork_totals(value.get("stats"))
    if counts:
        out["stats"] = counts
    reactions = value.get("reactions")
    if isinstance(reactions, list) and len(reactions) <= 32:
        selected: set[str] = set()
        for item in reactions:
            if isinstance(item, dict):
                if "userId" in item and bounded_int(item["userId"]) != owner:
                    continue
                item = item.get("reaction")
            if not isinstance(item, str) or item not in REACTIONS:
                break
            selected.add(item)
        else:
            out["reactions"] = sorted(selected)
    return out or None


class CardMetadata:
    def __init__(
        self,
        gateway: SocialGateway,
        counts: FollowerCounts,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.gateway, self.counts, self.clock = gateway, counts, clock
        self.lock = Lock()
        self.lane = BoundedSemaphore(2)
        self.starts: deque[float] = deque()
        self.creators: OrderedDict[CreatorKey, AvatarCache] = OrderedDict()
        self.pending: dict[CreatorKey, Event] = {}

    def avatar(self, owner: int, name: str, creator: int | None) -> str | None:
        with self.lock:
            cached = self.creators.get((owner, name.casefold(), creator))
        if cached and cached.source:
            try:
                resolved = (
                    creator
                    if creator is not None
                    else self.counts.resolve(owner, (name,)).get(name.casefold())
                )
            except sqlite3.Error, OSError, ValueError:
                return None
            if cached.ident == resolved:
                return cached.source
        return None

    def read(
        self,
        owner: int,
        targets: tuple[CardTarget, ...],
        reactions: bool,
        media: bool,
        allowed: Callable[[], bool],
        *,
        observe: Callable[[tuple[int, ...], list[object]], None] | None = None,
    ) -> dict[int, dict[str, object]]:
        if not targets or len(targets) > MAX_ARTWORKS:
            return {}
        can_refresh = self.lane.acquire(blocking=False)
        try:
            return self._read(owner, targets, reactions, media, allowed, can_refresh, observe)
        except sqlite3.Error, OSError, ValueError:
            return {}
        finally:
            if can_refresh:
                self.lane.release()

    def _read(
        self,
        owner: int,
        targets: tuple[CardTarget, ...],
        reactions: bool,
        media: bool,
        allowed: Callable[[], bool],
        can_refresh: bool,
        observe: Callable[[tuple[int, ...], list[object]], None] | None,
    ) -> dict[int, dict[str, object]]:
        now = self.clock()
        waiting: set[Event] = set()
        missing: list[tuple[CreatorKey, str]] = []
        with self.lock:
            while self.starts and self.starts[0] <= now - 10:
                self.starts.popleft()
            can_refresh = can_refresh and len(self.starts) < 8
            names = {(owner, name.casefold(), creator): name for _, name, creator in targets}
            for key, name in names.items():
                if (pending := self.pending.get(key)) is not None:
                    waiting.add(pending)
                elif can_refresh and (
                    (cached := self.creators.get(key)) is None or cached.next_attempt <= now
                ):
                    self.pending[key] = Event()
                    missing.append((key, name))
            if missing or (can_refresh and reactions):
                self.starts.append(now)
        stop, deadline = Event(), time.monotonic() + 4
        if missing:
            try:
                self._profiles(owner, missing, now, stop, deadline, allowed)
            finally:
                with self.lock:
                    for key, _ in missing:
                        self.pending.pop(key).set()
        for pending in waiting:
            pending.wait(max(0.0, deadline - time.monotonic()))
        if not allowed():
            return {}
        aliases = self.counts.resolve(owner, [name for _, name, cid in targets if cid is None])
        known = self.counts.lookup(
            owner,
            [
                cid
                for _, name, creator in targets
                if (cid := creator if creator is not None else aliases.get(name.casefold()))
                is not None
            ],
        )
        stamp = self.counts.clock()
        result: dict[int, dict[str, object]] = {}
        with self.lock:
            for ident, name, creator in targets:
                cached_avatar = self.creators.get((owner, name.casefold(), creator))
                resolved = creator if creator is not None else aliases.get(name.casefold())
                observation = known.get(resolved) if resolved is not None else None
                if (cached_avatar and cached_avatar.ident is not None) or observation is not None:
                    result[ident] = {
                        "followers": observation.count if observation else None,
                        "stale": bool(observation and not observation.fresh(stamp)),
                        "emerging": bool(observation and observation.count < EMERGING_FOLLOWERS),
                        "avatar": media
                        and bool(
                            cached_avatar
                            and cached_avatar.ident == resolved
                            and cached_avatar.source
                        ),
                    }
        if can_refresh and reactions:
            ids = tuple(ident for ident, *_ in targets)
            try:
                values = self.gateway.trait_batch("image.get", ids, owner, stop, deadline, allowed)
            except SocialError:
                values = []
            if observe is not None and values and allowed():
                observe(ids, values)
            for ident, value in zip(ids, values, strict=False):
                if data := artwork_metadata(value, ident, owner):
                    result.setdefault(ident, {}).update(data)
        return result if allowed() else {}

    def _profiles(
        self,
        owner: int,
        missing: list[tuple[CreatorKey, str]],
        now: float,
        stop: Event,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> None:
        observed_at = self.counts.clock()
        try:
            values = self.gateway.creator_profiles(
                tuple(name for _, name in missing), owner, stop, deadline, allowed
            )
        except SocialError:
            values = [None] * len(missing)
        if not allowed():
            return
        profiles = [
            creator_metadata(value, name, key[2])
            for (key, name), value in zip(missing, values, strict=True)
        ]
        # An unverified name lookup cannot attest that a creator-ID lookup failed.
        self.counts.reserve(
            owner, [row.ident for row in profiles if row is not None and row.followers is None]
        )
        self.counts.record(
            owner,
            [
                (profile.ident, name, profile.followers)
                for (_, name), profile in zip(missing, profiles, strict=True)
                if profile is not None
            ],
            observed_at,
        )
        with self.lock:
            for (key, _), profile in zip(missing, profiles, strict=True):
                old = self.creators.get(key)
                self.creators[key] = AvatarCache(
                    now + (CREATOR_TTL if profile and profile.followers is not None else RETRY_TTL),
                    profile.ident if profile else old.ident if old else None,
                    profile.avatar if profile else old.source if old else None,
                )
                self.creators.move_to_end(key)
            while len(self.creators) > CACHE_LIMIT:
                self.creators.popitem(last=False)
