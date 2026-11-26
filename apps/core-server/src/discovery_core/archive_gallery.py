"""Read-only SDK gallery queries over a selected Chicago archive window."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from .archive import CHICAGO, LEVELS, Archive, Window

Segment = Literal["all", "morning", "evening"]
PAGE_SIZE = 12
MAX_OFFSET = 12_000


@dataclass(frozen=True)
class GalleryWindow:
    day: date | None
    segment: Segment


def visible_window(day: date, segment: Segment) -> tuple[int, int]:
    if segment != "all":
        window = Window.on(day, segment)
        return window.start_ms, window.end_ms
    return Window.on(day, "morning").start_ms, Window.on(day, "evening").end_ms


class ArchiveGallery:
    def __init__(self, archive: Archive):
        self.archive = archive

    def popular(
        self, window: GalleryWindow, ratings: Sequence[str], offset: int, media: bool
    ) -> dict[str, object]:
        if not 0 <= offset <= MAX_OFFSET:
            raise ValueError("Gallery offset is out of range.")
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        placeholders = ",".join("?" for _ in levels)
        today = datetime.now(CHICAGO).date()
        earliest = date(2000, 1, 1)
        with self.archive.connection() as db:
            db.execute("BEGIN")
            day = window.day
            segments = ("morning", "evening") if window.segment == "all" else (window.segment,)
            segment_holes = ",".join("?" for _ in segments)
            if day is None and levels:
                # Prefer complete coverage for the currently allowed ratings.
                result = db.execute(
                    f"""SELECT day FROM feeds WHERE day BETWEEN ? AND ?
                        AND rating IN ({placeholders}) AND segment IN ({segment_holes})
                        GROUP BY day ORDER BY COUNT(*) FILTER (WHERE status='complete')=? DESC,
                        day DESC LIMIT 1""",  # noqa: S608 - placeholders only
                    (
                        earliest.isoformat(),
                        today.isoformat(),
                        *levels,
                        *segments,
                        len(segments) * len(levels),
                    ),
                ).fetchone()
                day = date.fromisoformat(result["day"]) if result else None
            day = day or today - timedelta(days=1)
            if not earliest <= day <= today:
                raise ValueError("Gallery date is out of range.")
            response: dict[str, object] = {
                "day": day.isoformat(),
                "segment": window.segment,
                "offset": offset,
                "pageSize": PAGE_SIZE,
                "hasNext": False,
                "coverage": "missing",
                "cards": [],
            }
            if not levels:
                return response
            complete, known = db.execute(
                f"""SELECT COUNT(*) FILTER (WHERE status='complete'), COUNT(*)
                    FROM feeds WHERE day=? AND rating IN ({placeholders})
                    AND segment IN ({segment_holes})""",  # noqa: S608 - placeholders only
                (day.isoformat(), *levels, *segments),
            ).fetchone()
            if complete == len(segments) * len(levels):
                response["coverage"] = "complete"
            elif known:
                response["coverage"] = "partial"
            db.create_function("creator_key", 1, str.casefold, deterministic=True)
            start, end = visible_window(day, window.segment)
            rows = db.execute(
                f"""WITH visible AS (
                    SELECT id, creator, media_type, thumbnail IS NOT NULL AS preview,
                    creator_key(creator) AS name_key, created_ms, max(0,reactions) AS reactions
                    FROM metadata WHERE rating IN ({placeholders}) AND created_ms>=?
                    AND created_ms<? AND availability='available' AND creator IS NOT NULL
                    AND creator<>'' AND media_type IN ('image','video')
                ), representatives AS (
                    SELECT *, total(reactions) OVER creator_group AS score,
                    max(created_ms) OVER creator_group AS newest,
                    count(*) OVER creator_group AS works,
                    first_value(creator) OVER (
                        PARTITION BY name_key ORDER BY created_ms DESC,id DESC
                    ) AS display_name,
                    row_number() OVER (
                        PARTITION BY name_key ORDER BY reactions DESC,created_ms DESC,id DESC
                    ) AS cover_order
                    FROM visible WINDOW creator_group AS (PARTITION BY name_key)
                ) SELECT id,display_name,media_type,preview,score,works
                    FROM representatives WHERE cover_order=1
                    ORDER BY score DESC,newest DESC,name_key LIMIT ? OFFSET ?""",  # noqa: S608
                (*levels, start, end, PAGE_SIZE + 1, offset),
            ).fetchall()
            response["hasNext"] = len(rows) > PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET
            response["cards"] = [
                {
                    "id": row["id"],
                    "creator": row["display_name"],
                    "media_type": row["media_type"],
                    "hasMedia": media and bool(row["preview"]),
                    "reactions": int(row["score"]),
                    "works": row["works"],
                }
                for row in rows[:PAGE_SIZE]
            ]
            return response

    def artwork(
        self, window: GalleryWindow, ratings: Sequence[str], artwork: int, media: bool
    ) -> dict[str, object] | None:
        day = window.day
        if day is None or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date():
            return None
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        if not levels:
            return None
        placeholders = ",".join("?" for _ in levels)
        start, end = visible_window(day, window.segment)
        params = (*levels, start, end)
        allowed = f"""rating IN ({placeholders}) AND created_ms>=? AND created_ms<?
            AND availability='available' AND creator IS NOT NULL AND creator<>''
            AND media_type IN ('image','video')"""
        with self.archive.connection() as db:
            db.execute("BEGIN")
            db.create_function("creator_key", 1, str.casefold, deterministic=True)
            row = db.execute(
                f"""SELECT id, created_ms, creator, media_type, thumbnail IS NOT NULL AS preview
                    FROM metadata WHERE id=? AND {allowed}""",  # noqa: S608
                (artwork, *params),
            ).fetchone()
            if row is None:
                return None
            neighbors = []
            for comparison, order in ((">", "ASC"), ("<", "DESC")):
                neighbor = db.execute(
                    f"""SELECT id FROM metadata WHERE {allowed} AND creator_key(creator)=?
                        AND (created_ms,id) {comparison} (?,?)
                        ORDER BY created_ms {order},id {order} LIMIT 1""",  # noqa: S608
                    (*params, row["creator"].casefold(), row["created_ms"], artwork),
                ).fetchone()
                neighbors.append(neighbor["id"] if neighbor is not None else None)
        return {
            "id": artwork,
            "creator": row["creator"],
            "media_type": row["media_type"],
            "hasMedia": media and bool(row["preview"]),
            "newer": neighbors[0],
            "older": neighbors[1],
        }

    def media(
        self, window: GalleryWindow, ratings: Sequence[str], artwork: int
    ) -> tuple[str, str] | None:
        day = window.day
        if day is None or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date():
            return None
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        if not levels:
            return None
        placeholders = ",".join("?" for _ in levels)
        with self.archive.connection() as db:
            row = db.execute(
                f"""SELECT thumbnail,media_type FROM metadata WHERE id=?
                    AND created_ms>=? AND created_ms<? AND rating IN ({placeholders})
                    AND availability='available' AND thumbnail IS NOT NULL
                    AND creator IS NOT NULL AND creator<>'' AND media_type IN ('image','video')""",  # noqa: S608
                (artwork, *visible_window(day, window.segment), *levels),
            ).fetchone()
        if row is None:
            return None
        return str(row["thumbnail"]), str(row["media_type"])
