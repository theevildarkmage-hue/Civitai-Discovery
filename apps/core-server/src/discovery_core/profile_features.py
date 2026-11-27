"""Explicit, bounded analysis of the owner's recent artwork and reaction tags."""

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .archive import LEVELS
from .civitai_gateway import bounded_int
from .recommendations import Context, Sample, recent_weights, tag_names
from .social_gateway import POSITIVE_REACTIONS, REACTIONS, SocialError, SocialGateway


@dataclass(frozen=True)
class Evidence:
    owner: int
    scope: str
    completed: int
    data: dict[str, object]


@dataclass
class AnalysisCheckpoint:
    owner: int
    scope: str
    expires: float
    reactions: Sample | None = None
    recent: Sample | None = None


def resumable_sample(sample: Sample, owner: int, *, recent: bool) -> Sample:
    rows: list[dict[str, object]] = []
    for row in sample.rows:
        tags = tag_names(row.get("tags"))
        kept: dict[str, object] = {
            "tags": [{"name": name} for name in sorted(tags)] if tags is not None else None,
        }
        if recent:
            author = row.get("user")
            if (
                not isinstance(author, dict)
                or type(author.get("id")) is not int
                or author["id"] != owner
            ):
                raise SocialError("account-unavailable")
            kept["user"] = {"id": owner}
            model_ids = row.get("modelVersionIds")
            if isinstance(model_ids, list):
                kept["modelVersionIds"] = [
                    checked
                    for value in model_ids[:32]
                    if (checked := bounded_int(value)) is not None
                ]
        else:
            reactions = row.get("reactions")
            if not isinstance(reactions, list) or len(reactions) > 32:
                raise SocialError("reaction-shape")
            found = sorted(
                {
                    reaction
                    for item in reactions
                    if isinstance(item, dict)
                    and type(item.get("userId")) is int
                    and item["userId"] == owner
                    and isinstance(reaction := item.get("reaction"), str)
                    and reaction in REACTIONS
                }
            )
            if not found:
                raise SocialError("account-unavailable")
            kept["reactions"] = [{"reaction": reaction, "userId": owner} for reaction in found]
        rows.append(kept)
    return Sample(tuple(rows), sample.clipped)


class ProfileFeatures:
    def __init__(self, gateway: SocialGateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job_cancel: threading.Event | None = None
        self.current: Evidence | None = None
        self.checkpoint: AnalysisCheckpoint | None = None
        self.running: int | None = None
        self.running_scope: str | None = None
        self.phase: str | None = None
        self.stopped: int | None = None
        self.failed: int | None = None
        self.retry_at = 0.0
        self.worker: threading.Thread | None = None

    def status(self, owner: int, scope: str) -> dict[str, object]:
        with self.lock:
            existing = self.current
            checkpoint = self.checkpoint
            active = self.running == owner and self.running_scope == scope
            return {
                "running": active and not (self.job_cancel and self.job_cancel.is_set()),
                "failed": self.failed == owner,
                "phase": self.phase if active else None,
                "stopped": self.stopped == owner,
                "canResume": bool(
                    checkpoint
                    and checkpoint.owner == owner
                    and checkpoint.scope == scope
                    and checkpoint.expires > time.monotonic()
                    and checkpoint.reactions is not None
                ),
                "draining": active and self.stopped == owner,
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
            self.running_scope = scope
            self.failed = None
            self.stopped = None
            checkpoint = self.checkpoint
            if (
                checkpoint is None
                or checkpoint.owner != owner
                or checkpoint.scope != scope
                or checkpoint.expires <= time.monotonic()
            ):
                checkpoint = AnalysisCheckpoint(owner, scope, time.monotonic() + 900)
                self.checkpoint = checkpoint
            self.phase = (
                "baseline"
                if checkpoint.recent is not None
                else "recent"
                if checkpoint.reactions is not None
                else "reactions"
            )
            cancel = threading.Event()
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._analyze,
                args=(owner, scope, ratings, omitted_tags, allowed, cancel, checkpoint),
                daemon=True,
                name="profile-insights",
            )
            self.worker.start()

    def cancel(self, owner: int, scope: str) -> None:
        with self.lock:
            if (
                self.running == owner
                and self.running_scope == scope
                and self.job_cancel is not None
            ):
                self.stopped = owner
                self.job_cancel.set()

    def erase(self, owner: int) -> None:
        with self.lock:
            if self.running == owner and self.job_cancel is not None:
                self.job_cancel.set()
            if self.current is not None and self.current.owner == owner:
                self.current = None
            if self.failed == owner:
                self.failed = None
            if self.stopped == owner:
                self.stopped = None
            if self.checkpoint is not None and self.checkpoint.owner == owner:
                self.checkpoint = None

    def _analyze(
        self,
        owner: int,
        scope: str,
        ratings: tuple[str, ...],
        omitted_tags: frozenset[str],
        allowed: Callable[[], bool],
        cancel: threading.Event,
        checkpoint: AnalysisCheckpoint,
    ) -> None:
        delay = 0.0
        try:

            def advance(phase: str, sample: Sample) -> None:
                if not allowed():
                    raise SocialError("account-unavailable")
                with self.lock:
                    if cancel.is_set() or self.checkpoint is not checkpoint:
                        raise SocialError("account-unavailable")
                    if phase == "recent":
                        checkpoint.reactions = sample
                    else:
                        checkpoint.recent = sample
                    self.phase = phase

            context = Context(self.gateway, owner, cancel, allowed)
            mask = sum(LEVELS[level] for level in ratings)
            reacted = checkpoint.reactions
            recent = checkpoint.recent
            if reacted is None:
                reacted = resumable_sample(
                    context.sample(reactions=REACTIONS, browsingLevel=mask), owner, recent=False
                )
                advance("recent", reacted)
            if recent is None:
                recent = resumable_sample(
                    context.sample(
                        userId=owner, publishedOnly=True, includeBaseModel=True, browsingLevel=mask
                    ),
                    owner,
                    recent=True,
                )
                advance("baseline", recent)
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
                    self.checkpoint = None
        except (SocialError, OSError, ValueError) as error:
            delay = max(3.0, error.retry) if isinstance(error, SocialError) else 3.0
            with self.lock:
                if not cancel.is_set():
                    self.failed = owner
        finally:
            with self.lock:
                self.running = None
                self.running_scope = None
                self.phase = None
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
