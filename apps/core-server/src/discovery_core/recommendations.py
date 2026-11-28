"""Bounded, owner-requested provider enrichment and pinned recommendation pages."""

from __future__ import annotations

import math
import sqlite3
import threading
import time
import uuid
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, TypedDict

from .archive import LEVELS
from .archive_gallery import MAX_OFFSET, PAGE_SIZE, ArchiveGallery, Cover, GalleryWindow
from .card_metadata import creator_metadata
from .civitai_gateway import bounded_int, bounded_text
from .comparison_baseline import ComparisonBaseline
from .follower_counts import FollowerCounts, follower_count
from .gallery_counts import GalleryCounts
from .gallery_taste import (
    Candidate,
    TasteObservation,
    distinctive_reaction_tags,
    distinctive_weights,
    order_for_you,
    recommendation_indicator,
)
from .profile_reacted_tags import ProfileReactionTags
from .provider_tags import tag_names as tag_names
from .reaction_tag_job import collect_reaction_tags
from .recommendation_tags import RecommendationTags
from .social_gateway import (
    POSITIVE_REACTIONS,
    REACTIONS,
    Cursor,
    OptionalTrait,
    SocialError,
    SocialGateway,
)
from .social_snapshots import SocialProjection
from .upload_history_job import collect_upload_history

if TYPE_CHECKING:
    from .profile_uploads import ProfileUploads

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


def cover_creators(
    covers: Sequence[Cover], counts: FollowerCounts, owner: int
) -> tuple[dict[int, int], tuple[str, ...]]:
    names = tuple(dict.fromkeys(row.creator for row in covers if row.author is None))
    aliases = counts.resolve_many(owner, names)
    return (
        {
            row.artwork: ident
            for row in covers
            if (ident := row.author or aliases.get(row.key)) is not None
        },
        tuple(name for name in names if name.casefold() not in aliases),
    )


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
    limit: int = SAMPLE_SIZE,
) -> tuple[list[dict[str, object]], Cursor | None]:
    if (
        not isinstance(data, dict)
        or "nextCursor" not in data
        or not isinstance(items := data.get("items"), list)
        or len(items) > limit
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

    def sample(
        self, *, pages_limit: int = SAMPLE_PAGES, page_limit: int = SAMPLE_SIZE, **query: object
    ) -> Sample:
        rows: dict[int, dict[str, object]] = {}
        cursors: set[str] = set()
        cursor: Cursor | None = None
        for _ in range(pages_limit):
            payload: dict[str, object] = {
                "limit": page_limit,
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
                ),
                page_limit,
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
        image_ids = tuple(row.artwork for row in covers[:MAX_WIRE_COVERS])
        covered, unresolved = cover_creators(covers, counts, self.owner)
        creator_ids = tuple(dict.fromkeys(covered.values()))
        cached_counts = counts.lookup_many(self.owner, creator_ids)
        now = counts.clock()
        pending = tuple(
            ident
            for ident in creator_ids
            if ident not in cached_counts or not cached_counts[ident].fresh(now)
        )
        tags: dict[int, Labels] = {}
        for start in range(0, len(image_ids) if read_tags else 0, 12):
            one = image_ids[start : start + 12]
            batch = self.gateway.trait_batch(
                "tag.getVotableTags", one, self.owner, self.stop, self.deadline, self.allowed
            )
            for ident, item in zip(one, batch, strict=True):
                if (known := tag_names(item)) is not None:
                    tags[ident] = known
        available = MAX_WIRE_COVERS
        for start in range(0, len(pending), 12):
            if available <= 0:
                break
            creators = counts.reserve(self.owner, pending[start : start + 12], min(12, available))
            if not creators:
                continue
            available -= len(creators)
            stamp = counts.clock()
            try:
                batch = self.gateway.trait_batch(
                    "user.getCreator", creators, self.owner, self.stop, self.deadline, self.allowed
                )
            except SocialError as issue:
                if str(issue) == "account-unavailable" or issue.rate_limited or issue.retry > 15:
                    raise
                available = 0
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
        for start in range(0, len(unresolved), 12):
            if available <= 0:
                break
            selected = counts.reserve_names(
                self.owner, unresolved[start : start + 12], min(12, available)
            )
            if not selected:
                continue
            available -= len(selected)
            stamp = counts.clock()
            try:
                records = self.gateway.creator_profiles(
                    selected, self.owner, self.stop, self.deadline, self.allowed
                )
            except SocialError as issue:
                if str(issue) == "account-unavailable" or issue.rate_limited or issue.retry > 15:
                    raise
                break
            if not self.allowed() or self.stop.is_set():
                raise SocialError("account-unavailable")
            verified = [
                (profile.ident, name, profile.followers)
                for name, data in zip(selected, records, strict=True)
                if (profile := creator_metadata(data, name, None)) is not None
            ]
            counts.record(self.owner, verified, stamp)
        # A concurrent retirement may have rejected a provider observation. Only
        # persisted owner-scoped aliases and counts can affect the selected cover.
        if unresolved:
            covered, _ = cover_creators(covers, counts, self.owner)
        creator_ids = tuple(dict.fromkeys(covered.values()))
        observations = counts.lookup_many(self.owner, creator_ids)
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

    def cover_resources(
        self,
        image_ids: tuple[int, ...],
        store: RecommendationTags | None,
        admitted: Callable[[], AbstractContextManager[None]],
    ) -> dict[int, tuple[int, ...]]:
        generation = store.generation(self.owner) if store is not None else 0
        result = {}
        if store is not None:
            result.update(store.lookup_models(self.owner, image_ids))
        pending = tuple(ident for ident in image_ids if ident not in result)[:MAX_WIRE_COVERS]
        for start in range(0, len(pending), 12):
            if time.monotonic() >= self.deadline:
                break
            one = pending[start : start + 12]
            batch = self.gateway.trait_batch(
                "image.getResources", one, self.owner, self.stop, self.deadline, self.allowed
            )
            observed = {
                ident: known
                for ident, item in zip(one, batch, strict=True)
                if (known := model_versions(item, ident)) is not None
            }
            if store is not None:
                credentials = self.gateway.credential()
                with admitted():
                    if (
                        self.stop.is_set()
                        or credentials is None
                        or credentials[0] != self.owner
                        or not store.record_models(self.owner, generation, observed)
                    ):
                        raise SocialError("account-unavailable")
            result.update(observed)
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


def sampled_taste(
    context: Context,
    ratings: int,
    base: Mapping[str, int],
    observed_baseline: int,
) -> tuple[dict[str, float], bool]:
    reacted = context.sample(reactions=REACTIONS, browsingLevel=ratings)
    observations = []
    partial = reacted.clipped
    for work in reacted.rows:
        reactions = work.get("reactions")
        if not isinstance(reactions, list) or len(reactions) > 32:
            raise SocialError("reaction-shape")
        owner_reactions = frozenset(
            value
            for row in reactions
            if isinstance(row, dict)
            and type(row.get("userId")) is int
            and row["userId"] == context.owner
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
    return distinctive_reaction_tags(observations, base, observed_baseline), partial


def comparison_evidence(
    context: Context,
    ratings: int,
    store: ComparisonBaseline | None,
    admitted: Callable[[], AbstractContextManager[None]],
    generation: str | None = None,
) -> tuple[Counter[str], int, bool]:
    if store is not None and generation is not None:
        try:
            with admitted():
                cached = store.read(context.owner, ratings, generation)
        except OSError, sqlite3.Error:
            cached = None
        if cached is not None:
            return Counter(cached.counts), cached.sampled, cached.clipped
    try:
        comparison = (
            context.sample(pages_limit=10, page_limit=100, browsingLevel=ratings)
            if store is not None
            else context.sample()
        )
    except SocialError as issue:
        if store is None or str(issue) == "account-unavailable":
            raise
        with admitted():
            previous = store.read(context.owner, ratings)
        if previous is None:
            raise
        return Counter(previous.counts), previous.sampled, True

    known: dict[int, Labels] = {}
    counts: Counter[str] = Counter()
    for work in comparison.rows:
        ident, tags = bounded_int(work.get("id")), tag_names(work.get("tags"))
        if ident is not None and tags is not None and len(tags) <= 128:
            known[ident] = tags
            counts.update(tags)
    partial = len(known) != len(comparison.rows)
    if store is not None:
        try:
            with admitted():
                saved = store.record(context.owner, ratings, known, None if partial else generation)
        except OSError, sqlite3.Error:
            return counts, len(known), True
        return Counter(saved.counts), saved.sampled, partial or saved.clipped
    return counts, len(known), partial or comparison.clipped


def prepare_candidates(
    covers: Sequence[Cover],
    archive: ArchiveGallery,
    context: Context,
    counts: FollowerCounts,
    scope: Scope,
    signals: SocialProjection,
    owner_name: str | None,
    seen: frozenset[str],
    *,
    tag_store: RecommendationTags | None = None,
    history: ProfileReactionTags | None = None,
    uploads: ProfileUploads | None = None,
    baseline_store: ComparisonBaseline | None = None,
    admitted: Callable[[], AbstractContextManager[None]] = nullcontext,
    progress: Callable[[TagCoverage], None] = lambda _: None,
    model_progress: Callable[[int], None] = lambda _: None,
) -> tuple[list[Candidate], bool]:
    ratings = sum(LEVELS[name] for name in scope.ratings)
    base, observed_baseline, incomplete_baseline = comparison_evidence(
        context, ratings, baseline_store, admitted, scope.signal
    )
    tally = None
    if history is not None:
        try:
            tally = history.ranking_tally(scope.owner, ratings, scope.signal, include_partial=True)
        except OSError, sqlite3.Error, ValueError:
            pass
    if tally is not None:
        taste = distinctive_weights(
            tally.total, tally.weights, tally.support, base, observed_baseline
        )
        incomplete = tally.partial
    elif history is None:
        taste, incomplete = sampled_taste(context, ratings, base, observed_baseline)
    else:
        taste, incomplete = {}, True
    partial = incomplete or incomplete_baseline
    own_tally = None
    if uploads is not None:
        try:
            own_tally = uploads.ranking_tally(scope.owner, ratings, include_partial=True)
        except OSError, sqlite3.Error, ValueError:
            pass
    if own_tally is not None:
        style = {
            name: item.weight
            for name, item in recent_signal_evidence(
                own_tally.tags,
                own_tally.total,
                base,
                observed_baseline,
            ).items()
        }
        familiar_models = (
            {version: count / own_tally.total for version, count in own_tally.models.items()}
            if own_tally.total
            else {}
        )
        partial = partial or own_tally.partial
    elif uploads is None:
        recent = context.sample(
            userId=scope.owner, publishedOnly=True, includeBaseModel=True, browsingLevel=ratings
        )
        partial = partial or recent.clipped
        for work in recent.rows:
            creator = work.get("user")
            if not isinstance(creator, dict) or bounded_int(creator.get("id")) != scope.owner:
                raise SocialError("account-unavailable")
            if work.get("tags") is None:
                partial = True
        style, familiar_models = recent_weights(recent.rows, base, observed_baseline)
    else:
        style, familiar_models, partial = {}, {}, True
    features, profiles = context.cover_features(covers, counts, read_tags=tag_store is None)
    if tag_store is not None:
        features = context.cover_tags(covers, tag_store, progress)
    models: dict[int, tuple[int, ...]] = {}
    if familiar_models:
        relevant = tuple(
            artwork for artwork, tags in features.items() if not tags.isdisjoint(style)
        )
        models = {ident: ids for ident, ids in archive.cover_models(relevant).items() if ids}
        missing = tuple(ident for ident in relevant if ident not in models)
        models.update(context.cover_resources(missing, tag_store, admitted))
        model_pending = sum(ident not in models for ident in missing)
        model_progress(model_pending)
        partial = partial or model_pending > 0
    partial = (
        partial
        or len(features) != len(covers)
        or any(item.artwork not in profiles for item in covers)
    )
    candidates = []
    affinities = signals.affinities((cover.author, cover.key) for cover in covers)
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
        affinity = affinities.get((author, cover.key), 0)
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
        history: ProfileReactionTags | None = None,
        uploads: ProfileUploads | None = None,
        baseline: ComparisonBaseline | None = None,
    ):
        self.archive = archive
        self.gateway = gateway
        self.counts = counts
        self.clock = clock
        self.tags = tags
        self.history = history
        self.uploads = uploads
        self.baseline = baseline
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job_cancel: threading.Event | None = None
        self.in_progress: Scope | None = None
        self.failed: Scope | None = None
        self.plans: OrderedDict[str, Plan] = OrderedDict()
        self.retry_at = 0.0
        self.worker: threading.Thread | None = None
        self.tag_progress: tuple[Scope, TagCoverage] | None = None
        self.model_progress: tuple[Scope, int] | None = None

    def begin(
        self,
        scope: Scope,
        signals: SocialProjection,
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
            self.model_progress = None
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
            if self.model_progress is not None and self.model_progress[0].owner == owner:
                self.model_progress = None
        if self.tags is not None:
            self.tags.erase(owner)
        if self.baseline is not None:
            self.baseline.erase(owner)

    def prepare_preview(
        self,
        scope: Scope,
        snapshot: SocialProjection,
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
        covered, _ = cover_creators(covers, self.counts, scope.owner)
        ids = tuple(dict.fromkeys(covered.values()))
        profiles = self.counts.lookup_many(scope.owner, ids)
        now = self.counts.clock()
        by_id = {row.artwork: row for row in covers}
        affinities = snapshot.affinities((row.author, row.key) for row in covers)
        ordered = order_for_you(
            [
                Candidate(
                    row.key,
                    row.artwork,
                    row.works,
                    row.quality,
                    followers=profile.count
                    if (ident := covered.get(row.artwork)) is not None
                    and (profile := profiles.get(ident)) is not None
                    and profile.fresh(now)
                    else None,
                    reacted=affinities.get((row.author, row.key), 0),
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
        signals: SocialProjection,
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

        def model_progress(pending: int) -> None:
            with self.lock:
                if not cancel.is_set() and self.in_progress == scope:
                    self.model_progress = scope, pending

        @contextmanager
        def admitted() -> Iterator[None]:
            if not allowed():
                raise SocialError("account-unavailable")
            with self.lock:
                if self.in_progress != scope or cancel.is_set():
                    raise SocialError("account-unavailable")
                yield

        try:
            if not allowed() or cancel.is_set():
                raise SocialError("account-unavailable")
            rows = self.archive.covers(scope.window, scope.ratings)
            context = Context(self.gateway, scope.owner, cancel, allowed)
            if rows and self.history is not None:
                history = self.history
                mask = sum(LEVELS[level] for level in scope.ratings)
                try:
                    tally = history.ranking_tally(scope.owner, mask, scope.signal)
                    if tally is None or tally.partial:
                        collect_reaction_tags(history, context, mask, scope.signal, admitted)
                except OSError, sqlite3.Error:
                    # Fall back to explicitly partial ranking if local evidence cannot be saved.
                    pass
                except SocialError as issue:
                    if str(issue) != "provider-busy":
                        raise
            if rows and self.uploads is not None:
                mask = sum(LEVELS[level] for level in scope.ratings)
                try:
                    if self.uploads.ranking_tally(scope.owner, mask) is None:
                        collect_upload_history(
                            self.uploads,
                            context,
                            mask,
                            admitted,
                            page_size=SAMPLE_SIZE,
                            parse=listing_page,
                            reserve=35,
                        )
                except OSError, sqlite3.Error:
                    # Keep ranking partial without opening a redundant provider listing.
                    pass
                except SocialError as issue:
                    if str(issue) != "provider-busy":
                        raise
            lookup = {row.artwork: row for row in rows}
            ranked, partial = (
                prepare_candidates(
                    rows,
                    self.archive,
                    context,
                    self.counts,
                    scope,
                    signals,
                    owner_name,
                    seen,
                    tag_store=self.tags,
                    history=self.history,
                    uploads=self.uploads,
                    baseline_store=self.baseline,
                    admitted=admitted,
                    progress=progress,
                    model_progress=model_progress,
                )
                if rows
                else ([], False)
            )
            for_you = tuple(lookup[row.artwork] for row in order_for_you(ranked))
            # v3 applies seen-last to the served Emerging view, after ranking.
            # Freeze the partition with this plan so later views cannot reorder a page.
            emerging = tuple(
                sorted(
                    (lookup[row.artwork] for row in order_for_you(ranked, emerging=True)),
                    key=lambda row: row.key in seen,
                )
            )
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
            "retryAfter": max(0, math.ceil(self.retry_at - self.clock())),
        }
        if self.tag_progress is not None and self.tag_progress[0] == scope:
            state["tagCoverage"] = self.tag_progress[1]
        if self.model_progress is not None and self.model_progress[0] == scope:
            state["modelPending"] = self.model_progress[1]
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
