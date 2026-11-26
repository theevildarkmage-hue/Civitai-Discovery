"""Bounded, scoped creator and artwork decoration, separate from the archive index."""

import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import BoundedSemaphore, Event, Lock

from .account_avatar import profile_picture
from .civitai_gateway import bounded_int
from .social_gateway import REACTIONS, SocialError, SocialGateway

MAX_ARTWORKS = 12
COUNT_KEYS = ("likeCount", "heartCount", "laughCount", "cryCount")
CREATOR_TTL = 86400
RETRY_TTL = 300
CACHE_LIMIT = 2048
CardTarget = tuple[int, str, int | None]


@dataclass(frozen=True)
class CreatorCardMetadata:
    followers: int | None
    avatar: str | None
    expires: float


def creator_metadata(
    value: object, name: str, expected: int | None, now: float
) -> CreatorCardMetadata | None:
    if not isinstance(value, dict) or (ident := bounded_int(value.get("id"))) is None:
        return None
    if expected is not None and ident != expected:
        return None
    reported = value.get("username")
    if not isinstance(reported, str) or reported.casefold() != name.casefold():
        return None
    stats = value.get("stats")
    count = (
        bounded_int(stats.get("followerCountAllTime"), zero=True)
        if isinstance(stats, dict)
        else None
    )
    return CreatorCardMetadata(count, profile_picture(value, ident), now + CREATOR_TTL)


def artwork_metadata(value: object, artwork: int, owner: int) -> dict[str, object] | None:
    if not isinstance(value, dict) or bounded_int(value.get("id")) != artwork:
        return None
    out: dict[str, object] = {}
    counts = value.get("stats")
    if isinstance(counts, dict):
        out["stats"] = {
            key: number
            for key in COUNT_KEYS
            if (number := bounded_int(counts.get(key + "AllTime"), zero=True)) is not None
        }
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
    def __init__(self, gateway: SocialGateway, clock: Callable[[], float] = time.monotonic):
        self.gateway, self.clock = gateway, clock
        self.lock = Lock()
        self.lane = BoundedSemaphore(2)
        self.starts: deque[float] = deque()
        self.creators: OrderedDict[
            tuple[int, str, int | None], tuple[float, CreatorCardMetadata | None]
        ] = OrderedDict()

    def avatar(self, owner: int, name: str, creator: int | None) -> str | None:
        with self.lock:
            cached = self.creators.get((owner, name.casefold(), creator))
            return cached[1].avatar if cached and cached[1] else None

    def read(
        self,
        owner: int,
        targets: tuple[CardTarget, ...],
        reactions: bool,
        media: bool,
        allowed: Callable[[], bool],
    ) -> dict[int, dict[str, object]]:
        if not targets or len(targets) > MAX_ARTWORKS or not self.lane.acquire(blocking=False):
            return {}
        try:
            return self._read(owner, targets, reactions, media, allowed)
        finally:
            self.lane.release()

    def _read(
        self,
        owner: int,
        targets: tuple[CardTarget, ...],
        reactions: bool,
        media: bool,
        allowed: Callable[[], bool],
    ) -> dict[int, dict[str, object]]:
        now = self.clock()
        with self.lock:
            while self.starts and self.starts[0] <= now - 10:
                self.starts.popleft()
            if len(self.starts) >= 8:
                return {}
            self.starts.append(now)
            names = {(owner, name.casefold(), creator): name for _, name, creator in targets}
            missing = [
                (key, name)
                for key, name in names.items()
                if self.creators.get(key, (float("-inf"), None))[0] <= now
            ]
        stop, deadline = Event(), time.monotonic() + 4
        if missing:
            try:
                values = self.gateway.creator_profiles(
                    tuple(name for _, name in missing), owner, stop, deadline, allowed
                )
            except SocialError:
                values = [None] * len(missing)
            if not allowed():
                return {}
            with self.lock:
                for (key, name), value in zip(missing, values, strict=True):
                    profile = creator_metadata(value, name, key[2], now)
                    if profile is not None and profile.followers is None:
                        old = self.creators.get(key, (0, None))[1]
                        if old and old.followers is not None:
                            profile = CreatorCardMetadata(
                                old.followers, profile.avatar, old.expires
                            )
                    previous = self.creators.get(key, (0, None))[1]
                    if previous and previous.expires > now + CREATOR_TTL:
                        continue
                    self.creators[key] = (
                        now
                        + (
                            CREATOR_TTL
                            if profile and profile.expires > now and profile.followers is not None
                            else RETRY_TTL
                        ),
                        profile or previous,
                    )
                    self.creators.move_to_end(key)
                while len(self.creators) > CACHE_LIMIT:
                    self.creators.popitem(last=False)
        result: dict[int, dict[str, object]] = {}
        with self.lock:
            for ident, name, creator in targets:
                profile = self.creators.get((owner, name.casefold(), creator), (0, None))[1]
                if profile:
                    result[ident] = {
                        "followers": profile.followers,
                        "stale": profile.expires <= now,
                        "avatar": media and bool(profile.avatar),
                    }
        if reactions:
            ids = tuple(ident for ident, *_ in targets)
            try:
                values = self.gateway.trait_batch("image.get", ids, owner, stop, deadline, allowed)
            except SocialError:
                values = []
            for ident, value in zip(ids, values, strict=False):
                if data := artwork_metadata(value, ident, owner):
                    result.setdefault(ident, {}).update(data)
        return result if allowed() else {}
