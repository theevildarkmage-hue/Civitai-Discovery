"""Explicit, bounded analysis of the owner's recent artwork and reaction tags."""

import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from .archive import LEVELS
from .civitai_gateway import bounded_int
from .profile_evidence import SavedReport
from .profile_reacted_tags import ProfileReactionTags, ReactionEvidence
from .profile_summary import reaction_mix
from .profile_uploads import (
    ModelLabel,
    ProfileUploads,
    UploadSummary,
    normalize_label,
    normalize_upload,
)
from .reaction_tag_job import collect_reaction_tags
from .recommendations import (
    SAMPLE_SIZE,
    Context,
    Sample,
    listing_page,
    recent_signal_evidence,
    recent_weights,
    tag_names,
)
from .social_gateway import MAX_PAGES, POSITIVE_REACTIONS, REACTIONS, SocialError, SocialGateway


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
    uploads: UploadSummary | None = None
    reaction_history: ReactionEvidence | None = None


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
    def __init__(self, gateway: SocialGateway, uploads: Path | None = None):
        self.gateway = gateway
        self.uploads = ProfileUploads(uploads) if uploads is not None else None
        self.reacted_tags = (
            ProfileReactionTags(uploads.with_name("profile-reaction-tags.sqlite"))
            if uploads is not None
            else None
        )
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job_cancel: threading.Event | None = None
        self.current: Evidence | None = None
        self.last_load: tuple[int, str] | None = None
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
            if (
                self.uploads is not None
                and (existing is None or (existing.owner, existing.scope) != (owner, scope))
                and self.last_load != (owner, scope)
            ):
                self.last_load = (owner, scope)
                try:
                    saved = self.uploads.read_report(owner, scope)
                except OSError, sqlite3.Error, SocialError, ValueError:
                    saved = None
                if saved:
                    existing = Evidence(owner, scope, saved[0], saved[1].model_dump())
                    self.current = existing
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
                    and (
                        checkpoint.reactions is not None or checkpoint.reaction_history is not None
                    )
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
        *,
        activity_generation: str | None = None,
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
                if checkpoint.recent is not None or checkpoint.uploads is not None
                else "recent"
                if checkpoint.reactions is not None or checkpoint.reaction_history is not None
                else "reactions"
            )
            cancel = threading.Event()
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._analyze,
                args=(
                    owner,
                    scope,
                    ratings,
                    omitted_tags,
                    allowed,
                    cancel,
                    checkpoint,
                    activity_generation,
                ),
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
            if self.last_load is not None and self.last_load[0] == owner:
                self.last_load = None
            if self.failed == owner:
                self.failed = None
            if self.stopped == owner:
                self.stopped = None
            if self.checkpoint is not None and self.checkpoint.owner == owner:
                self.checkpoint = None
            if self.uploads is not None:
                self.uploads.erase(owner)
            if self.reacted_tags is not None:
                self.reacted_tags.erase(owner)

    def _archive_uploads(
        self, archive: ProfileUploads, context: Context, mask: int, checkpoint: AnalysisCheckpoint
    ) -> UploadSummary:
        owner = context.owner

        def authorize() -> None:
            if not context.allowed() or context.stop.is_set():
                raise SocialError("account-unavailable")

        authorize()
        with self.lock:
            if context.stop.is_set() or self.checkpoint is not checkpoint:
                raise SocialError("account-unavailable")
            state = archive.begin(owner, mask)
        finished = False
        upload_deadline = min(context.deadline - 14, time.monotonic() + 75)
        for _ in range(MAX_PAGES - state.pages):
            query: dict[str, object] = {
                "limit": SAMPLE_SIZE,
                "period": "AllTime",
                "sort": "Newest",
                "include": ["tags"],
                "userId": owner,
                "publishedOnly": True,
                "includeBaseModel": True,
                "browsingLevel": mask,
            }
            if state.cursor is not None:
                query["cursor"] = state.cursor
            try:
                rows, cursor = listing_page(
                    self.gateway.taste_listing(
                        query, owner, context.stop, upload_deadline, context.allowed
                    )
                )
                normalized = [normalize_upload(row, owner, mask) for row in rows]
                authorize()
                with self.lock:
                    if context.stop.is_set() or self.checkpoint is not checkpoint:
                        raise SocialError("account-unavailable")
                    state = archive.append(state, normalized, cursor)
            except SocialError as error:
                if str(error) in {"account-unavailable", "provider-busy"}:
                    raise
                authorize()
                break
            if state.cursor is None:
                finished = True
                break
        authorize()
        with self.lock:
            if context.stop.is_set() or self.checkpoint is not checkpoint:
                raise SocialError("account-unavailable")
            result = archive.summary(owner, mask)
            if result is None:
                raise SocialError("snapshot-shape")
            if not finished:
                result = replace(result, covered=False)
            checkpoint.uploads = result
            self.phase = "baseline"
            return result

    def _model_labels(
        self, archive: ProfileUploads, context: Context, versions: tuple[int, ...]
    ) -> dict[int, ModelLabel]:
        owner = context.owner
        with self.lock:
            if context.stop.is_set():
                raise SocialError("account-unavailable")
            self.phase = "models"
            labels = archive.labels(owner, versions)
        for version in versions:
            if version in labels:
                continue
            try:
                raw = self.gateway.public_model_version(
                    version, owner, context.stop, context.deadline, context.allowed
                )
            except SocialError as error:
                if context.stop.is_set() or not context.allowed():
                    raise SocialError("account-unavailable") from error
                if str(error) in {"provider-busy", "request-budget"}:
                    break
                continue
            if (label := normalize_label(raw, version)) is None:
                continue
            if not context.allowed():
                raise SocialError("account-unavailable")
            with self.lock:
                if context.stop.is_set():
                    raise SocialError("account-unavailable")
                archive.label(owner, version, label)
                labels[version] = label
        return labels

    def _analyze(
        self,
        owner: int,
        scope: str,
        ratings: tuple[str, ...],
        omitted_tags: frozenset[str],
        allowed: Callable[[], bool],
        cancel: threading.Event,
        checkpoint: AnalysisCheckpoint,
        activity_generation: str | None,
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
            reaction_history = checkpoint.reaction_history
            recent = checkpoint.recent
            uploads = checkpoint.uploads

            @contextmanager
            def admitted() -> Iterator[None]:
                if not allowed():
                    raise SocialError("account-unavailable")
                with self.lock:
                    if cancel.is_set() or self.checkpoint is not checkpoint:
                        raise SocialError("account-unavailable")
                    yield

            if reaction_history is None and self.reacted_tags is not None and activity_generation:
                context.deadline = time.monotonic() + 170
                reaction_history = collect_reaction_tags(
                    self.reacted_tags, context, mask, activity_generation, admitted
                )
                with admitted():
                    checkpoint.reaction_history = reaction_history
                    self.phase = "recent"
            if reacted is None and reaction_history is None:
                reacted = resumable_sample(
                    context.sample(reactions=REACTIONS, browsingLevel=mask), owner, recent=False
                )
                advance("recent", reacted)
            if uploads is None and self.uploads is not None:
                uploads = self._archive_uploads(self.uploads, context, mask, checkpoint)
            if recent is None and uploads is None:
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
            recent_reactions: Counter[str] = Counter()
            eligible = 0
            unknown = False
            for row in general.rows:
                names = tag_names(row.get("tags"))
                if names is None:
                    unknown = True
                else:
                    observed += 1
                    baseline.update(names - omitted_tags)
            reacted_rows = reacted.rows if reacted else ()
            for row in reacted_rows:
                reactions = row.get("reactions")
                if not isinstance(reactions, list) or len(reactions) > 32:
                    raise SocialError("reaction-shape")
                matched = {
                    reaction
                    for item in reactions
                    if isinstance(item, dict)
                    and type(item.get("userId")) is int
                    and item["userId"] == owner
                    and isinstance(reaction := item.get("reaction"), str)
                }
                if not matched:
                    raise SocialError("account-unavailable")
                recent_reactions.update(matched)
                if not all(name not in POSITIVE_REACTIONS for name in matched):
                    names = tag_names(row.get("tags"))
                    if names is None:
                        unknown = True
                    else:
                        eligible += 1
                        tags.update(names - omitted_tags)
            history_facts = None
            reacted_count = len(reacted_rows)
            denominator = eligible
            if reaction_history is not None:
                eligible = reaction_history.tagged
                denominator = reaction_history.works
                tags = Counter(
                    {
                        name: count
                        for name, count in reaction_history.counts.items()
                        if name not in omitted_tags
                    }
                )
                recent_reactions = Counter(reaction_history.recent_reactions)
                reacted_count = reaction_history.recent_works
                history_facts = {
                    "scanned": reaction_history.works,
                    "tagged": reaction_history.tagged,
                    "complete": reaction_history.complete,
                }
                unknown = unknown or bool(
                    not reaction_history.complete
                    or reaction_history.clipped
                    or reaction_history.tagged != reaction_history.works
                )
            recent_rows = recent.rows if recent else ()
            for row in recent_rows:
                author = row.get("user")
                if (
                    not isinstance(author, dict)
                    or type(author.get("id")) is not int
                    or author["id"] != owner
                ):
                    raise SocialError("account-unavailable")
                if row.get("tags") is None:
                    unknown = True
            style, models = recent_weights(recent_rows, baseline, observed)
            works = len(recent_rows)
            history = None
            labels: dict[int, ModelLabel] = {}
            if uploads is not None:
                works = uploads.count
                strong = recent_signal_evidence(
                    {
                        name: count
                        for name, count in uploads.tags.items()
                        if name not in omitted_tags
                    },
                    works,
                    baseline,
                    observed,
                )
                style = {name: item.weight for name, item in strong.items()}
                models = (
                    {version: count / works for version, count in uploads.models.items()}
                    if works
                    else {}
                )
                unknown = unknown or bool(
                    uploads.without_tags or not uploads.covered or uploads.clipped_tags
                )
                history = {
                    "covered": uploads.covered,
                    "oldest": uploads.oldest,
                    "newest": uploads.newest,
                    "tagged": works - uploads.without_tags,
                    "distinctTags": len(uploads.tags.keys() - omitted_tags),
                    "signals": [
                        {
                            "name": name,
                            "images": item.images,
                            "percent": item.percent,
                            "lift": item.lift,
                        }
                        for name, item in sorted(
                            strong.items(),
                            key=lambda pair: (-pair[1].weight, -pair[1].images, pair[0]),
                        )[:16]
                    ],
                }
                if self.uploads is not None:
                    labels = self._model_labels(self.uploads, context, tuple(uploads.models)[:8])
            lift = [
                (name, round((count / denominator) / (baseline[name] / observed), 1), count)
                for name, count in tags.items()
                if count >= max(5, round(denominator * 0.005))
                and baseline[name]
                and denominator
                and observed
                and (count / denominator) / (baseline[name] / observed) > 1.2
            ]
            lift.sort(key=lambda row: (-row[1], -row[2], row[0]))
            data: dict[str, object] = {
                "reactionSample": eligible,
                "baselineSample": observed,
                "recentWorks": works,
                "uploadHistory": history,
                "reactionHistory": history_facts,
                "recentReactedWorks": reacted_count,
                "recentReactionMix": reaction_mix(recent_reactions),
                "distinctTags": len(tags),
                "partial": unknown
                or bool(reacted and reacted.clipped)
                or bool(recent and recent.clipped)
                or general.clipped,
                "topTags": [
                    {"name": name, "images": count, "percent": round(100 * count / denominator, 1)}
                    for name, count in sorted(
                        tags.items(), key=lambda entry: (-entry[1], entry[0])
                    )[:16]
                ],
                "distinctiveTags": [
                    {"name": name, "lift": weight, "images": count}
                    for name, weight, count in lift[:16]
                ],
                "styleTags": [
                    {"name": name, "weight": round(weight, 2)}
                    for name, weight in sorted(
                        style.items(), key=lambda entry: (-entry[1], entry[0])
                    )
                    if name not in omitted_tags
                ][:16],
                "models": [
                    {
                        "version": number,
                        "percent": round(100 * value, 1),
                        "images": uploads.models[number] if uploads else round(works * value),
                        "model": labels[number].model if number in labels else None,
                        "modelName": labels[number].model_name if number in labels else None,
                        "versionName": labels[number].version_name if number in labels else None,
                    }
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
                    completed = int(time.time())
                    if self.uploads is not None:
                        self.uploads.save_report(
                            owner, scope, completed, SavedReport.model_validate(data)
                        )
                    self.current = Evidence(owner, scope, completed, data)
                    self.last_load = (owner, scope)
                    self.checkpoint = None
        except (SocialError, OSError, ValueError, sqlite3.Error) as error:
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
