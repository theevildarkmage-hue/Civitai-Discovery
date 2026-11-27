"""Explicit, bounded analysis of the owner's recent artwork and reaction tags."""

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .archive import LEVELS
from .recommendations import Context, recent_weights, tag_names
from .social_gateway import POSITIVE_REACTIONS, REACTIONS, SocialError, SocialGateway


@dataclass(frozen=True)
class Evidence:
    owner: int
    scope: str
    completed: int
    data: dict[str, object]


class ProfileFeatures:
    def __init__(self, gateway: SocialGateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job_cancel: threading.Event | None = None
        self.current: Evidence | None = None
        self.running: int | None = None
        self.failed: int | None = None
        self.retry_at = 0.0
        self.worker: threading.Thread | None = None

    def status(self, owner: int, scope: str) -> dict[str, object]:
        with self.lock:
            existing = self.current
            return {
                "running": self.running == owner
                and not (self.job_cancel and self.job_cancel.is_set()),
                "failed": self.failed == owner,
                "data": existing.data
                if existing and existing.owner == owner and existing.scope == scope
                else None,
            }

    def begin(
        self,
        owner: int,
        scope: str,
        ratings: tuple[str, ...],
        omitted_tags: frozenset[str],
        allowed: Callable[[], bool],
    ) -> None:
        with self.lock:
            if self.stop.is_set() or self.running is not None or time.monotonic() < self.retry_at:
                return
            self.running = owner
            self.failed = None
            cancel = threading.Event()
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._analyze,
                args=(owner, scope, ratings, omitted_tags, allowed, cancel),
                daemon=True,
                name="profile-insights",
            )
            self.worker.start()

    def erase(self, owner: int) -> None:
        with self.lock:
            if self.running == owner and self.job_cancel is not None:
                self.job_cancel.set()
            if self.current is not None and self.current.owner == owner:
                self.current = None
            if self.failed == owner:
                self.failed = None

    def _analyze(
        self,
        owner: int,
        scope: str,
        ratings: tuple[str, ...],
        omitted_tags: frozenset[str],
        allowed: Callable[[], bool],
        cancel: threading.Event,
    ) -> None:
        delay = 0.0
        try:
            context = Context(self.gateway, owner, cancel, allowed)
            mask = sum(LEVELS[level] for level in ratings)
            reacted = context.sample(reactions=REACTIONS, browsingLevel=mask)
            recent = context.sample(
                userId=owner, publishedOnly=True, includeBaseModel=True, browsingLevel=mask
            )
            general = context.sample(browsingLevel=mask)
            observed = 0
            baseline: Counter[str] = Counter()
            tags: Counter[str] = Counter()
            eligible = 0
            unknown = False
            for row in general.rows:
                names = tag_names(row.get("tags"))
                if names is None:
                    unknown = True
                else:
                    observed += 1
                    baseline.update(names - omitted_tags)
            for row in reacted.rows:
                reactions = row.get("reactions")
                if not isinstance(reactions, list) or len(reactions) > 32:
                    raise SocialError("reaction-shape")
                matched = [
                    item.get("reaction")
                    for item in reactions
                    if isinstance(item, dict)
                    and type(item.get("userId")) is int
                    and item["userId"] == owner
                    and isinstance(item.get("reaction"), str)
                ]
                if not matched:
                    raise SocialError("account-unavailable")
                if not all(name not in POSITIVE_REACTIONS for name in matched):
                    names = tag_names(row.get("tags"))
                    if names is None:
                        unknown = True
                    else:
                        eligible += 1
                        tags.update(names - omitted_tags)
            for row in recent.rows:
                author = row.get("user")
                if (
                    not isinstance(author, dict)
                    or type(author.get("id")) is not int
                    or author["id"] != owner
                ):
                    raise SocialError("account-unavailable")
                if row.get("tags") is None:
                    unknown = True
            style, models = recent_weights(recent.rows, baseline, observed)
            lift = [
                (name, round((count / eligible) / (baseline[name] / observed), 1))
                for name, count in tags.items()
                if count >= 5
                and baseline[name]
                and eligible
                and observed
                and (count / eligible) / (baseline[name] / observed) > 1.2
            ]
            lift.sort(key=lambda row: (-row[1], row[0]))
            data = {
                "reactionSample": eligible,
                "baselineSample": observed,
                "recentWorks": len(recent.rows),
                "partial": unknown or reacted.clipped or recent.clipped or general.clipped,
                "topTags": [
                    {"name": name, "images": count}
                    for name, count in sorted(
                        tags.items(), key=lambda entry: (-entry[1], entry[0])
                    )[:16]
                ],
                "distinctiveTags": [{"name": name, "lift": weight} for name, weight in lift[:16]],
                "styleTags": [
                    {"name": name, "weight": round(weight, 2)}
                    for name, weight in sorted(
                        style.items(), key=lambda entry: (-entry[1], entry[0])
                    )
                    if name not in omitted_tags
                ][:16],
                "models": [
                    {"version": number, "percent": round(100 * value, 1)}
                    for number, value in sorted(
                        models.items(), key=lambda entry: (-entry[1], entry[0])
                    )[:16]
                ],
            }
            grant = self.gateway.credential()
            if not allowed() or cancel.is_set() or grant is None or grant[0] != owner:
                raise SocialError("account-unavailable")
            with self.lock:
                if not cancel.is_set():
                    self.current = Evidence(owner, scope, int(time.time()), data)
        except (SocialError, OSError, ValueError) as error:
            delay = max(3.0, error.retry) if isinstance(error, SocialError) else 3.0
            with self.lock:
                if not cancel.is_set():
                    self.failed = owner
        finally:
            with self.lock:
                self.running = None
                self.retry_at = time.monotonic() + (0 if cancel.is_set() else delay)
                self.job_cancel = None

    @contextmanager
    def lifecycle(self) -> Iterator[None]:
        try:
            yield
        finally:
            with self.lock:
                self.stop.set()
                if self.job_cancel is not None:
                    self.job_cancel.set()
                worker = self.worker
            if worker is not None:
                worker.join(timeout=8)
