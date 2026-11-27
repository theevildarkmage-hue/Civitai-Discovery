"""Typed, monotonic public observations attached to an existing archive artwork."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .archive import LEVELS, Archive, ArchiveError
from .civitai_gateway import bounded_int, bounded_text
from .listing_evidence import (
    complete_reaction_count,
    observed_counts,
    observed_hash,
    observed_model,
)

OBSERVATION_KEY = "_publicCountsAt"


@dataclass(frozen=True)
class ArchiveTarget:
    artwork: int
    creator: str
    creator_id: int | None
    rating: int
    timestamp: int
    source: str | None


@dataclass(frozen=True)
class PublicObservation:
    target: ArchiveTarget
    counts: dict[str, int]
    reaction_total: int | None
    model: str | None
    visual_hash: str | None


def inspect_observation(raw: object, target: ArchiveTarget) -> PublicObservation | None:
    if (
        not isinstance(raw, dict)
        or bounded_int(raw.get("id")) != target.artwork
        or raw.get("availability") != "Public"
        or raw.get("ingestion") != "Scanned"
        or raw.get("needsReview") is not None
        or raw.get("blockedFor")
        or bounded_int(raw.get("nsfwLevel")) != target.rating
        or not isinstance(user := raw.get("user"), dict)
        or user.get("deletedAt")
        or (creator := bounded_int(user.get("id"))) is None
        or (target.creator_id is not None and target.creator_id != creator)
        or (name := bounded_text(user.get("username"), 200)) is None
        or name.casefold() != target.creator.casefold()
    ):
        return None
    counts = observed_counts(raw.get("stats"), accrued=True)
    return PublicObservation(
        target,
        counts,
        complete_reaction_count(counts),
        observed_model(raw.get("baseModel")),
        observed_hash(raw.get("hash")),
    )


def targets_for(archive: Archive, ids: tuple[int, ...]) -> dict[int, ArchiveTarget]:
    if not 1 <= len(ids) <= 12 or len(set(ids)) != len(ids):
        return {}
    holes = ",".join("?" for _ in ids)
    with archive.connection() as db:
        return {
            row["id"]: ArchiveTarget(
                row["id"],
                row["creator"],
                row["creator_id"],
                row["rating"],
                row["created_ms"],
                row["thumbnail"],
            )
            for row in db.execute(
                f"""SELECT id,creator,creator_id,rating,created_ms,thumbnail FROM metadata
                    WHERE id IN ({holes}) AND availability='available' AND creator IS NOT NULL""",  # noqa: S608
                ids,
            )
            if isinstance(row["creator"], str)
            and row["creator"]
            and row["rating"] in LEVELS.values()
        }


def store_observations(
    archive: Archive,
    observations: Sequence[PublicObservation],
    when: int,
    allowed: Callable[[], bool],
    *,
    allow_model_change: bool = False,
) -> int:
    if not 1 <= len(observations) <= 12 or not allowed():
        return 0
    written = 0
    with archive.write() as db:
        for observation in observations:
            prior = observation.target
            row = db.execute(
                """SELECT creator,creator_id,rating,created_ms,thumbnail,availability,stats,
                    observed_at FROM metadata WHERE id=?""",
                (prior.artwork,),
            ).fetchone()
            if (
                row is None
                or tuple(row[:6])
                != (
                    prior.creator,
                    prior.creator_id,
                    prior.rating,
                    prior.timestamp,
                    prior.source,
                    "available",
                )
                or row["observed_at"] > when
            ):
                continue
            try:
                old = json.loads(row["stats"])
            except ValueError, TypeError, RecursionError:
                old = {}
            if not isinstance(old, dict):
                old = {}
            last = old.get(OBSERVATION_KEY)
            if type(last) is int and last > when:
                continue
            stamp = None
            if observation.reaction_total is not None:
                # Partial totals are useful for a card presentation, but must never
                # replace a stored ranking score or pretend the returned zeros are complete.
                stored = {
                    **observed_counts(old, accrued=False),
                    **observation.counts,
                    OBSERVATION_KEY: when,
                }
                stamp = json.dumps(stored, separators=(",", ":"))
            written += db.execute(
                """UPDATE metadata SET base_model=COALESCE(?,base_model),
                       visual_hash=COALESCE(?,visual_hash),
                       stats=COALESCE(?,stats),reactions=COALESCE(?,reactions) WHERE id=?""",
                (
                    observation.model if allow_model_change else None,
                    observation.visual_hash,
                    stamp,
                    observation.reaction_total,
                    prior.artwork,
                ),
            ).rowcount
        if not allowed():
            raise ArchiveError("Artwork observation authority was retired.")
    return written
