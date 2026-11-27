"""Scoped build receipts and non-destructive staged publication."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from .archive import (
    LINK_ARTWORK,
    MAX_PAGE,
    Archive,
    ArchiveError,
    Window,
    bind_archive_coverage,
    checked_ratings,
    merge_observed_artwork,
)


@dataclass(frozen=True)
class BuildProgress:
    expected: int
    complete: int
    paused: int
    pages: int
    records: int
    retry_at: int | None
    attempts: int
    problem: str | None


def _keys(windows: Sequence[Window], ratings: tuple[int, ...]) -> Iterator[tuple[Window, int]]:
    if (
        not windows
        or len(windows) > 2
        or len({window.segment for window in windows}) != len(windows)
    ):
        raise ValueError("Choose one gallery day and its finished periods.")
    if len({window.day for window in windows}) != 1:
        raise ValueError("Choose one gallery day.")
    for window in windows:
        for rating in checked_ratings(ratings):
            yield window, rating


def build_progress(
    archive: Archive, windows: Sequence[Window], ratings: tuple[int, ...], now: int
) -> BuildProgress:
    keys = tuple(_keys(windows, ratings))
    values = tuple(
        value for window, rating in keys for value in (window.day, window.segment, rating)
    )
    holes = ",".join(["(?,?,?)"] * len(keys))
    with archive.connection() as db:
        db.execute("BEGIN")
        bind_archive_coverage(db)
        row = db.execute(
            f"""SELECT COUNT(*) FILTER (WHERE status='complete' AND archive_canonical(day,segment,start_ms,end_ms)),
                COUNT(*) FILTER (WHERE status='paused'), COALESCE(SUM(pages),0),
                MIN(due) FILTER (WHERE status='partial' AND attempts>0 AND due>?),
                COALESCE(MAX(attempts),0),
                CASE WHEN COUNT(*) FILTER(WHERE problem='capture-volume-unverified') THEN 'capture-volume-unverified'
                     WHEN COUNT(*) FILTER(WHERE problem='history-window') THEN 'history-window'
                     WHEN COUNT(*) FILTER(WHERE problem='listing-rating-unverified') THEN 'listing-rating-unverified'
                     WHEN COUNT(*) FILTER(WHERE problem='retired-listing-cursor') THEN 'retired-listing-cursor'
                     ELSE NULL END
                FROM feeds WHERE (day,segment,rating) IN ({holes})""",  # noqa: S608
            (now, *values),
        ).fetchone()
        # Progress belongs to the selected feed receipts, not every cached artwork.
        records = db.execute(
            f"""SELECT COUNT(DISTINCT image_id) FROM membership
                WHERE (day,segment,rating) IN ({holes})""",  # noqa: S608
            values,
        ).fetchone()[0]
    return BuildProgress(
        len(keys), int(row[0]), int(row[1]), int(row[2]), int(records), row[3], int(row[4]), row[5]
    )


def pause_build(archive: Archive, windows: Sequence[Window], ratings: tuple[int, ...]) -> None:
    with archive.write() as db:
        db.executemany(
            """UPDATE feeds SET status='paused' WHERE day=? AND segment=? AND rating=?
               AND status IN ('queued','partial')""",
            [(window.day, window.segment, rating) for window, rating in _keys(windows, ratings)],
        )


def publish_rebuild(
    destination: Archive,
    staging: Archive,
    windows: Sequence[Window],
    ratings: tuple[int, ...],
    *,
    allowed: Callable[[], bool] = lambda: True,
) -> None:
    """Merge a complete, exact staged job without resetting any original receipt."""
    if staging.path.resolve() == destination.path.resolve():
        raise ArchiveError("A rebuild must use an isolated archive.")
    keys = tuple(_keys(windows, ratings))
    with staging.connection() as source, destination.write() as target:
        if not allowed():
            raise ArchiveError("Archive rebuild authority was retired.")
        source.execute("BEGIN")
        for window, rating in keys:
            key = (window.day, window.segment, rating)
            fresh = source.execute(
                """SELECT start_ms,end_ms,status,pages,watermark FROM feeds
                   WHERE day=? AND segment=? AND rating=?""",
                key,
            ).fetchone()
            original = target.execute(
                """SELECT start_ms,end_ms,status FROM feeds
                   WHERE day=? AND segment=? AND rating=?""",
                key,
            ).fetchone()
            bounds = (window.start_ms, window.end_ms)
            if fresh is None or tuple(fresh[:3]) != (*bounds, "complete"):
                raise ArchiveError("The staged archive did not prove complete coverage.")
            if original is None or tuple(original) != (*bounds, "complete"):
                raise ArchiveError("The saved archive changed during the rebuild.")
            listing = source.execute(
                """SELECT metadata.* FROM membership
                   JOIN metadata ON metadata.id=membership.image_id
                   WHERE membership.day=? AND membership.segment=? AND membership.rating=?""",
                key,
            )
            while rows := listing.fetchmany(MAX_PAGE):
                identities = [row[0] for row in rows]
                merge_observed_artwork(target, [tuple(row) for row in rows], identities)
                target.executemany(
                    LINK_ARTWORK,
                    [(*key, ident, *bounds) for ident in identities],
                )
            target.execute(
                """UPDATE feeds SET cursor=NULL,pages=?,empty_runs=0,watermark=?,attempts=0,
                   due=0,problem=NULL WHERE day=? AND segment=? AND rating=?""",
                (fresh[3], fresh[4], *key),
            )
        if not allowed():
            raise ArchiveError("Archive rebuild authority was retired.")
