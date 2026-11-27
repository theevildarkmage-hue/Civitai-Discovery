"""Bounded, owner-requested provider enrichment and pinned recommendation pages."""

import math
import sqlite3
import threading
import time
import uuid
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal, TypedDict

from .archive import LEVELS
from .archive_gallery import MAX_OFFSET, PAGE_SIZE, ArchiveGallery, Cover, GalleryWindow
from .civitai_gateway import bounded_int, bounded_text
from .follower_counts import FollowerCounts, follower_count
from .gallery_counts import GalleryCounts
from .gallery_taste import (
    Candidate,
    TasteObservation,
    distinctive_reaction_tags,
    order_for_you,
    recommendation_indicator,
)
from .recommendation_tags import RecommendationTags
from .social_gateway import (
    POSITIVE_REACTIONS,
    REACTIONS,
    Cursor,
    OptionalTrait,
    SocialError,
    SocialGateway,
)
from .social_snapshots import SocialSnapshot

MAX_WIRE_COVERS = 96
SAMPLE_SIZE = 50
SAMPLE_PAGES = 3
PAGE_TTL = 15 * 60
MAX_PLANS = 4
PlanView = Literal["for-you", "emerging"]
Labels = frozenset[str]


class TagCoverage(TypedDict):
    total: int
    analyzed: int
    unavailable: int
    pending: int


def tag_coverage(ids: tuple[int, ...], saved: Mapping[int, Labels | None]) -> TagCoverage:
    unavailable = sum(ident in saved and saved[ident] is None for ident in ids)
    analyzed = sum(saved.get(ident) is not None for ident in ids)
    return {
        "total": len(ids),
        "analyzed": analyzed,
        "unavailable": unavailable,
        "pending": len(ids) - analyzed - unavailable,
    }


class RecommendationOutdated(ValueError):
    pass


def tag_names(data: object) -> Labels | None:
    if data is None:
        return None
    if not isinstance(data, list) or len(data) > 512:
        raise SocialError("tag-shape")
    tags: set[str] = set()
    for row in data:
        if not isinstance(row, dict) or (name := bounded_text(row.get("name"), 160)) is None:
            raise SocialError("tag-shape")
        if clean := name.strip().casefold():
            tags.add(clean)
    return frozenset(tags)


def model_versions(data: object, artwork: int) -> tuple[int, ...] | None:
    if data is None:
        return None
    if not isinstance(data, list) or len(data) > 128:
        raise SocialError("resource-shape")
    versions = []
    for item in data:
        if not isinstance(item, dict) or bounded_int(item.get("imageId")) != artwork:
            raise SocialError("resource-shape")
        if item.get("detected") is True and (ident := bounded_int(item.get("modelVersionId"))):
            versions.append(ident)
    return tuple(dict.fromkeys(versions))[:32]


def listing_page(
    data: object,
) -> tuple[list[dict[str, object]], Cursor | None]:
    if (
        not isinstance(data, dict)
        or "nextCursor" not in data
        or not isinstance(items := data.get("items"), list)
        or len(items) > SAMPLE_SIZE
        or any(not isinstance(item, dict) or bounded_int(item.get("id")) is None for item in items)
    ):
        raise SocialError("listing-shape")
    cursor = data["nextCursor"]
    if (
        cursor is not None
        and bounded_int(cursor, zero=True) is None
        and bounded_text(cursor, 1024) is None
    ):
        raise SocialError("provider-cursor")
    return items, cursor


@dataclass(frozen=True)
class Sample:
    rows: tuple[dict[str, object], ...]
    clipped: bool


@dataclass(frozen=True)
class Scope:
    app: str
    approval: str
    owner: int
    signal: str
    window: GalleryWindow
    ratings: tuple[str, ...]
    projection: str = field(default="", compare=False, repr=False)


@dataclass(frozen=True)
class Plan:
    scope: Scope
    generation: str
    expires: float
    for_you: tuple[Cover, ...]
    emerging: tuple[Cover, ...]
    partial: bool
    indicators: dict[int, dict[str, object]]
    counts: dict[PlanView, GalleryCounts | None]
    provisional: bool = False


class Context:
    def __init__(
        self,
        gateway: SocialGateway,
        owner: int,
        stop: threading.Event,
        allowed: Callable[[], bool],
    ):
        self.gateway = gateway
        self.owner = owner
        self.stop = stop
        self.allowed = allowed
        self.deadline = time.monotonic() + 110

    def sample(self, **query: object) -> Sample:
        rows: dict[int, dict[str, object]] = {}
        cursors: set[str] = set()
        cursor: Cursor | None = None
        for _ in range(SAMPLE_PAGES):
            payload: dict[str, object] = {
                "limit": SAMPLE_SIZE,
                "period": "AllTime",
                "sort": "Newest",
                "include": ["tags"],
                "browsingLevel": sum(LEVELS.values()),
                **query,
            }
            if cursor is not None:
                payload["cursor"] = cursor
            batch, cursor = listing_page(
                self.gateway.taste_listing(
                    payload, self.owner, self.stop, self.deadline, self.allowed
                )
            )
            for item in batch:
                ident = bounded_int(item["id"])
                if ident is not None:
                    rows.setdefault(ident, item)
            if cursor is None:
                return Sample(tuple(rows.values()), False)
            if str(cursor) in cursors:
                raise SocialError("provider-cursor")
            cursors.add(str(cursor))
        return Sample(tuple(rows.values()), True)

    def cover_features(
        self, covers: Sequence[Cover], counts: FollowerCounts, *, read_tags: bool = True
    ) -> tuple[dict[int, Labels], dict[int, int]]:
        image_ids = tuple(row.artwork for row in covers)
        aliases = counts.resolve(self.owner, [row.creator for row in covers if row.author is None])
        covered = {
            row.artwork: ident
            for row in covers
            if (ident := row.author or aliases.get(row.creator.casefold())) is not None
        }
        creator_ids = tuple(dict.fromkeys(covered.values()))
        tags: dict[int, Labels] = {}
        for start in range(0, len(image_ids) if read_tags else 0, 12):
            one = image_ids[start : start + 12]
            batch = self.gateway.trait_batch(
                "tag.getVotableTags", one, self.owner, self.stop, self.deadline, self.allowed
            )
            for ident, item in zip(one, batch, strict=True):
                if (known := tag_names(item)) is not None:
                    tags[ident] = known
        for start in range(0, len(creator_ids), 12):
            creators = counts.reserve(self.owner, creator_ids[start : start + 12])
            if not creators:
                continue
            stamp = counts.clock()
            try:
                batch = self.gateway.trait_batch(
                    "user.getCreator", creators, self.owner, self.stop, self.deadline, self.allowed
                )
            except SocialError:
                break
            if not self.allowed() or self.stop.is_set():
                raise SocialError("account-unavailable")
            counts.record(
                self.owner,
                [
                    (ident, None, follower_count(item, ident))
                    for ident, item in zip(creators, batch, strict=True)
                ],
                stamp,
            )
        observations = counts.lookup(self.owner, creator_ids)
        now = counts.clock()
        return tags, {
            artwork: row.count
            for artwork, ident in covered.items()
            if (row := observations.get(ident)) is not None and row.fresh(now)
        }

    def cover_tags(
        self,
        covers: Sequence[Cover],
        store: RecommendationTags,
        progress: Callable[[TagCoverage], None],
    ) -> dict[int, Labels]:
        image_ids = tuple(row.artwork for row in covers)
        generation = store.generation(self.owner)
        results = store.lookup(self.owner, image_ids)
        progress(tag_coverage(image_ids, results))
        pending = tuple(ident for ident in image_ids if ident not in results)[:MAX_WIRE_COVERS]
        for start in range(0, len(pending), 12):
            ids = pending[start : start + 12]
            batch = self.gateway.trait_batch(
                "tag.getVotableTags",
                ids,
                self.owner,
                self.stop,
                self.deadline,
                self.allowed,
                typed_missing=True,
            )
            observed: dict[int, Labels | None] = {}
            for ident, value in zip(ids, batch, strict=True):
                if value is OptionalTrait.MISSING:
                    observed[ident] = None
                elif (known := tag_names(value)) is not None:
                    observed[ident] = known
                else:
                    raise SocialError("tag-shape")
            credentials = self.gateway.credential()
            if (
                self.stop.is_set()
                or not self.allowed()
                or credentials is None
                or credentials[0] != self.owner
                or not store.record(self.owner, generation, observed)
            ):
                raise SocialError("account-unavailable")
            results.update(observed)
            progress(tag_coverage(image_ids, results))
        return {ident: row for ident, row in results.items() if row is not None}

    def cover_resources(self, image_ids: tuple[int, ...]) -> dict[int, tuple[int, ...]]:
        result = {}
        for start in range(0, len(image_ids), 12):
            one = image_ids[start : start + 12]
            batch = self.gateway.trait_batch(
                "image.getResources", one, self.owner, self.stop, self.deadline, self.allowed
            )
            for ident, item in zip(one, batch, strict=True):
                if (known := model_versions(item, ident)) is not None:
                    result[ident] = known
        return result


@dataclass(frozen=True)
class RecentSignal:
    images: int
    percent: float
    lift: float | None
    weight: float


def recent_signal_evidence(
    support: Mapping[str, int],
    total: int,
    baseline: Mapping[str, int],
    sampled: int,
) -> dict[str, RecentSignal]:
    if not total:
        return {}
    result = {}
    for name, count in support.items():
        if count < max(3, math.ceil(total * 0.10)):
            continue
        proportion = count / total
        baseline_count = baseline.get(name, 0)
        lift = proportion * sampled / baseline_count if sampled and baseline_count else None
        if lift is not None and lift < 1.5:
            continue
        weight = proportion * min(3, 1 + math.log2(lift)) if lift else proportion
        result[name] = RecentSignal(
            count, round(100 * proportion, 1), round(lift, 1) if lift else None, weight
        )
    return result


def recent_weights(
    works: Sequence[dict[str, object]],
    baseline: Counter[str],
    sampled: int,
) -> tuple[dict[str, float], dict[int, float]]:
    support: Counter[str] = Counter()
    model_support: Counter[int] = Counter()
    for row in works:
        support.update(tag_names(row.get("tags")) or ())
        raw = row.get("modelVersionIds")
        if isinstance(raw, list):
            model_support.update(
                {ident for value in raw[:32] if (ident := bounded_int(value)) is not None}
            )
    if not works:
        return {}, {}
    evidence = recent_signal_evidence(support, len(works), baseline, sampled)
    return (
        {name: item.weight for name, item in evidence.items()},
        {ident: count / len(works) for ident, count in model_support.items()},
    )


def prepare_candidates(
    covers: Sequence[Cover],
    archive: ArchiveGallery,
    context: Context,
    counts: FollowerCounts,
    scope: Scope,
    signals: SocialSnapshot,
    owner_name: str | None,
    seen: frozenset[str],
    *,
    tag_store: RecommendationTags | None = None,
    progress: Callable[[TagCoverage], None] = lambda _: None,
) -> tuple[list[Candidate], bool]:
    reacted = context.sample(reactions=REACTIONS)
    recent = context.sample(userId=scope.owner, publishedOnly=True, includeBaseModel=True)
    comparison = context.sample()
    base: Counter[str] = Counter()
    observed_baseline = 0
    for work in comparison.rows:
        tags = tag_names(work.get("tags"))
        if tags is not None:
            base.update(tags)
            observed_baseline += 1
    observations = []
    partial = (
        reacted.clipped
        or recent.clipped
        or comparison.clipped
        or observed_baseline != len(comparison.rows)
    )
    for work in reacted.rows:
        reactions = work.get("reactions")
        if not isinstance(reactions, list) or len(reactions) > 32:
            raise SocialError("reaction-shape")
        owner_reactions = frozenset(
            value
            for row in reactions
            if isinstance(row, dict)
            and type(row.get("userId")) is int
            and row["userId"] == scope.owner
            and isinstance(value := row.get("reaction"), str)
            and value in REACTIONS
        )
        if not owner_reactions:
            raise SocialError("reaction-shape")
        tags = tag_names(work.get("tags"))
        if tags is None:
            partial = True
        if not owner_reactions.isdisjoint(POSITIVE_REACTIONS):
            observations.append(TasteObservation(tags or frozenset(), owner_reactions))
    for work in recent.rows:
        creator = work.get("user")
        if not isinstance(creator, dict) or bounded_int(creator.get("id")) != scope.owner:
            raise SocialError("account-unavailable")
        if work.get("tags") is None:
            partial = True
    taste = distinctive_reaction_tags(observations, base, observed_baseline)
    style, familiar_models = recent_weights(recent.rows, base, observed_baseline)
    features, profiles = context.cover_features(
        covers[:MAX_WIRE_COVERS], counts, read_tags=tag_store is None
    )
    if tag_store is not None:
        features = context.cover_tags(covers, tag_store, progress)
    models: dict[int, tuple[int, ...]] = {}
    if familiar_models:
        relevant = tuple(
            artwork for artwork, tags in features.items() if not tags.isdisjoint(style)
        )
        models = {ident: ids for ident, ids in archive.cover_models(relevant).items() if ids}
        missing = tuple(ident for ident in relevant if ident not in models)
        models.update(context.cover_resources(missing))
        partial = partial or any(ident not in models for ident in missing)
    partial = (
        partial
        or len(features) != len(covers)
        or any(item.artwork not in profiles for item in covers)
    )
    candidates = []
    for cover in covers:
        names = features.get(cover.artwork, frozenset())
        taste_tags = tuple(
            sorted(names.intersection(taste), key=lambda tag: (-taste[tag], tag))[:3]
        )
        recent_tags = tuple(
            sorted(names.intersection(style), key=lambda tag: (-style[tag], tag))[:3]
        )
        author = cover.author
        own = (
            author == scope.owner
            if author is not None
            else owner_name is not None and owner_name.casefold() == cover.key
        )
        affinity = (
            signals.reaction_counts.get(author, int(author in signals.reacted))
            if author is not None
            else int(cover.key in signals.names)
        )
        candidates.append(
            Candidate(
                cover.key,
                cover.artwork,
                cover.works,
                cover.quality,
                math.fsum(taste.get(tag, 0) for tag in sorted(names)),
                math.fsum(style.get(tag, 0) for tag in sorted(names)),
                max(
                    (familiar_models.get(ident, 0) for ident in models.get(cover.artwork, ())),
                    default=0,
                ),
                profiles.get(cover.artwork),
                affinity,
                author in signals.followed,
                own,
                cover.key in seen,
                taste_tags,
                recent_tags,
            )
        )
    return candidates, partial


class Recommendations:
    def __init__(
        self,
        archive: ArchiveGallery,
        gateway: SocialGateway,
        counts: FollowerCounts,
        clock: Callable[[], float] = time.monotonic,
        *,
        tags: RecommendationTags | None = None,
    ):
        self.archive = archive
        self.gateway = gateway
        self.counts = counts
        self.clock = clock
        self.tags = tags
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job_cancel: threading.Event | None = None
        self.in_progress: Scope | None = None
        self.failed: Scope | None = None
        self.plans: OrderedDict[str, Plan] = OrderedDict()
        self.retry_at = 0.0
        self.worker: threading.Thread | None = None
        self.tag_progress: tuple[Scope, TagCoverage] | None = None

    def begin(
        self,
        scope: Scope,
        signals: SocialSnapshot,
        owner_name: str | None,
        allowed: Callable[[], bool],
        seen: frozenset[str] = frozenset(),
    ) -> None:
        with self.lock:
            if self.stop.is_set() or self.in_progress is not None or self.clock() < self.retry_at:
                return
            self.in_progress = scope
            self.failed = None
            self.tag_progress = None
            cancel = threading.Event()
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._prepare,
                args=(scope, signals, owner_name, allowed, seen, cancel),
                daemon=True,
                name="gallery-recommendations",
            )
            self.worker.start()

    def erase(self, owner: int) -> None:
        with self.lock:
            if self.in_progress and self.in_progress.owner == owner and self.job_cancel is not None:
                self.job_cancel.set()
            for token, plan in tuple(self.plans.items()):
                if plan.scope.owner == owner:
                    del self.plans[token]
            if self.failed is not None and self.failed.owner == owner:
                self.failed = None
            if self.tag_progress is not None and self.tag_progress[0].owner == owner:
                self.tag_progress = None
        if self.tags is not None:
            self.tags.erase(owner)

    def prepare_preview(
        self,
        scope: Scope,
        snapshot: SocialSnapshot,
        owner_name: str | None,
        seen: frozenset[str],
    ) -> None:
        """Publish a stable local fallback without fetching any provider evidence."""
        if snapshot.owner != scope.owner or snapshot.generation != scope.signal:
            return
        with self.lock:
            if self._owned_plan(scope, "for-you", None) is not None:
                return
        covers = self.archive.covers(scope.window, scope.ratings)
        if not covers:
            return
        profiles = {}
        ids = tuple(dict.fromkeys(row.author for row in covers if row.author is not None))
        for start in range(0, len(ids), MAX_WIRE_COVERS):
            profiles.update(self.counts.lookup(scope.owner, ids[start : start + MAX_WIRE_COVERS]))
        now = self.counts.clock()
        by_id = {row.artwork: row for row in covers}
        ordered = order_for_you(
            [
                Candidate(
                    row.key,
                    row.artwork,
                    row.works,
                    row.quality,
                    followers=profile.count
                    if row.author is not None
                    and (profile := profiles.get(row.author)) is not None
                    and profile.fresh(now)
                    else None,
                    reacted=snapshot.reaction_counts.get(
                        row.author, int(row.author in snapshot.reacted)
                    )
                    if row.author is not None
                    else int(row.key in snapshot.names),
                    followed=row.author in snapshot.followed,
                    own=row.author == scope.owner
                    or (
                        row.author is None
                        and owner_name is not None
                        and row.key == owner_name.casefold()
                    ),
                    seen=row.key in seen,
                )
                for row in covers
            ],
        )
        preview = Plan(
            scope,
            uuid.uuid4().hex,
            self.clock() + PAGE_TTL,
            tuple(by_id[row.artwork] for row in ordered),
            (),
            True,
            {},
            {
                "for-you": self.archive.summary(
                    scope.window, scope.ratings, frozenset(row.key for row in ordered)
                ),
                "emerging": None,
            },
            provisional=True,
        )
        with self.lock:
            if not self.stop.is_set() and self._owned_plan(scope, "for-you", None) is None:
                self._publish(preview)

    def _owned_plan(self, scope: Scope, view: PlanView, generation: str | None) -> Plan | None:
        now = self.clock()
        for token, row in tuple(self.plans.items()):
            if row.expires <= now:
                del self.plans[token]
        selected = None
        if generation is not None:
            selected = self.plans.get(generation)
        else:
            rank = tuple(
                row
                for row in reversed(self.plans.values())
                if row.scope == scope and (not row.provisional or view == "for-you")
            )
            selected = next((row for row in rank if not row.provisional), rank[0] if rank else None)
        if (
            selected is None
            or selected.scope != scope
            or (selected.provisional and view != "for-you")
        ):
            return None
        return selected

    def _publish(self, plan: Plan) -> None:
        self.plans[plan.generation] = plan
        while len(self.plans) > MAX_PLANS:
            self.plans.popitem(last=False)

    def _prepare(
        self,
        scope: Scope,
        signals: SocialSnapshot,
        owner_name: str | None,
        allowed: Callable[[], bool],
        seen: frozenset[str],
        cancel: threading.Event,
    ) -> None:
        delay = 15.0

        def progress(value: TagCoverage) -> None:
            with self.lock:
                if not cancel.is_set() and self.in_progress == scope:
                    self.tag_progress = scope, value

        try:
            if not allowed() or cancel.is_set():
                raise SocialError("account-unavailable")
            rows = self.archive.covers(scope.window, scope.ratings)
            lookup = {row.artwork: row for row in rows}
            ranked, partial = (
                prepare_candidates(
                    rows,
                    self.archive,
                    Context(self.gateway, scope.owner, cancel, allowed),
                    self.counts,
                    scope,
                    signals,
                    owner_name,
                    seen,
                    tag_store=self.tags,
                    progress=progress,
                )
                if rows
                else ([], False)
            )
            for_you = tuple(lookup[row.artwork] for row in order_for_you(ranked))
            emerging = tuple(lookup[row.artwork] for row in order_for_you(ranked, emerging=True))
            draft = Plan(
                scope,
                uuid.uuid4().hex,
                self.clock() + PAGE_TTL,
                for_you,
                emerging,
                partial,
                {
                    row.artwork: details
                    for row in ranked
                    if (details := recommendation_indicator(row)) is not None
                },
                {
                    "for-you": self.archive.summary(
                        scope.window, scope.ratings, frozenset(row.key for row in for_you)
                    ),
                    "emerging": self.archive.summary(
                        scope.window, scope.ratings, frozenset(row.key for row in emerging)
                    ),
                },
            )
            credentials = self.gateway.credential() if rows else None
            if (
                not allowed()
                or cancel.is_set()
                or (rows and (credentials is None or credentials[0] != scope.owner))
            ):
                raise SocialError("account-unavailable")
            with self.lock:
                if not cancel.is_set():
                    self._publish(draft)
                    if self.tag_progress is not None and self.tag_progress[1]["pending"]:
                        delay = 0.0
        except (SocialError, OSError, ValueError, sqlite3.Error) as error:
            if isinstance(error, SocialError):
                delay = max(delay, error.retry)
            with self.lock:
                if not cancel.is_set():
                    self.failed = scope
        finally:
            with self.lock:
                self.retry_at = self.clock() + (0 if cancel.is_set() else delay)
                self.in_progress = None
                self.job_cancel = None

    def _status(self, scope: Scope, plan: Plan | None) -> dict[str, object]:
        provisional = plan is not None and plan.provisional
        failed = self.failed == scope
        state: dict[str, object] = {
            "generation": plan.generation if plan else None,
            "ready": plan is not None and not provisional,
            "provisional": provisional,
            "refreshing": self.in_progress == scope,
            "busy": self.in_progress is not None and self.in_progress != scope,
            "failed": failed,
            "partial": plan.partial if plan else False,
            "retryAfter": max(0, math.ceil(self.retry_at - self.clock())) if failed else 0,
        }
        if self.tag_progress is not None and self.tag_progress[0] == scope:
            state["tagCoverage"] = self.tag_progress[1]
        return state

    def status(self, scope: Scope, view: PlanView) -> dict[str, object]:
        with self.lock:
            return self._status(scope, self._owned_plan(scope, view, None))

    def read(
        self, scope: Scope, view: PlanView, offset: int, generation: str | None, media: bool
    ) -> tuple[list[dict[str, object]], bool, dict[str, object]]:
        with self.lock:
            plan = self._owned_plan(scope, view, generation)
            if (offset or generation is not None) and (
                plan is None or generation != plan.generation
            ):
                raise RecommendationOutdated("Recommendation selection expired.")
            state = self._status(scope, plan)
            state["counts"] = plan.counts[view] if plan else None
            if plan is None:
                return [], False, state
            rows = plan.emerging if view == "emerging" else plan.for_you
            page = rows[offset : offset + PAGE_SIZE]
        visible = self.archive.visible_covers(scope.window, scope.ratings, page)
        state["countsAtStart"] = scope.projection != plan.scope.projection or len(visible) != len(
            page
        )
        return (
            [
                {
                    **row.card(media),
                    **(
                        {"indicator": indicator}
                        if (indicator := plan.indicators.get(row.artwork)) is not None
                        else {}
                    ),
                }
                for row in page
                if row.artwork in visible
            ],
            len(rows) > offset + PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET,
            state,
        )

    @contextmanager
    def running(self) -> Iterator[None]:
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
