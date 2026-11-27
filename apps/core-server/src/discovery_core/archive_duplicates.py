"""Request-free duplicate signals from allowed, already archived metadata."""

from collections.abc import Sequence
from datetime import datetime
from time import monotonic
from typing import TypedDict

from .archive import CHICAGO, LEVELS, Archive
from .archive_gallery import GalleryWindow, visible_window
from .content_policy import Audience


class DuplicateReport(TypedDict):
    scope: str
    imageCount: int
    hashedImages: int
    hashCoveragePercent: float
    duplicateGroups: int
    duplicateUploads: int
    crossCreatorGroups: int
    crossDayGroups: int


def duplicate_report(
    archive: Archive,
    ratings: Sequence[str],
    audience: Audience | None,
    window: GalleryWindow | None = None,
) -> DuplicateReport:
    day = window.day if window is not None else None
    scope = day.isoformat() if day is not None else "all"
    if day is not None and window is not None and window.segment != "all":
        scope += f"#{window.segment}"
    report: DuplicateReport = {
        "scope": scope,
        "imageCount": 0,
        "hashedImages": 0,
        "hashCoveragePercent": 0.0,
        "duplicateGroups": 0,
        "duplicateUploads": 0,
        "crossCreatorGroups": 0,
        "crossDayGroups": 0,
    }
    levels = tuple(dict.fromkeys(LEVELS[label] for label in ratings))
    if not levels:
        return report

    def local_day(stamp: int) -> str | None:
        try:
            return datetime.fromtimestamp(stamp / 1000, CHICAGO).date().isoformat()
        except OverflowError, OSError, ValueError:
            return None

    def creator_key(creator: int | None, username: str | None) -> str | None:
        # A name is a visual grouping fallback, not authority to read or act.
        return (
            f"id:{creator}"
            if creator is not None
            else f"name:{username.casefold()}"
            if username
            else None
        )

    def visible(artwork: int, creator: int | None, username: str | None) -> bool:
        return audience is None or audience.allows(artwork, creator, username)

    dates = ""
    params: tuple[int, ...] = levels
    if day is not None and window is not None:
        dates = "AND created_ms>=? AND created_ms<?"
        params = (*params, *visible_window(day, window.segment))
    levels_sql = ",".join("?" for _ in levels)
    limit = monotonic() + 7
    with archive.connection() as db:
        db.set_progress_handler(lambda: int(monotonic() >= limit), 8_192)
        db.create_function("chicago_day", 1, local_day, deterministic=True)
        db.create_function("duplicate_creator", 2, creator_key, deterministic=True)
        db.create_function("duplicate_visible", 3, visible, deterministic=True)
        counts = db.execute(
            f"""WITH visible AS MATERIALIZED (
                    SELECT visual_hash,width,height,created_ms,creator_id,creator
                    FROM metadata WHERE rating IN ({levels_sql}) {dates}
                    AND availability='available' AND media_type IN ('image','video')
                    AND duplicate_visible(id,creator_id,creator)
                ), groups AS (
                    SELECT COUNT(*) copies,
                        COUNT(DISTINCT duplicate_creator(creator_id,creator)) creators,
                        COUNT(DISTINCT chicago_day(created_ms)) days
                    FROM visible WHERE NULLIF(TRIM(visual_hash),'') IS NOT NULL
                    GROUP BY visual_hash,width,height HAVING COUNT(*)>1
                )
                SELECT (SELECT COUNT(*) FROM visible),
                       (SELECT COUNT(*) FROM visible WHERE NULLIF(TRIM(visual_hash),'') IS NOT NULL),
                       COUNT(*),COALESCE(SUM(copies-1),0),
                       COALESCE(SUM(creators>1),0),COALESCE(SUM(days>1),0)
                FROM groups""",  # noqa: S608 - only fixed predicates and placeholders
            params,
        ).fetchone()
    total, hashes, groups, uploads, creators, days = map(int, counts)
    report.update(
        {
            "imageCount": total,
            "hashedImages": hashes,
            "hashCoveragePercent": round(hashes * 100 / total, 2) if total else 0.0,
            "duplicateGroups": groups,
            "duplicateUploads": uploads,
            "crossCreatorGroups": creators,
            "crossDayGroups": days,
        }
    )
    return report
