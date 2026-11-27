"""Indexed capture receipts for the gallery date picker, without reading artwork."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Literal, TypedDict

from .archive import CHICAGO, LEVELS, Archive, bind_archive_coverage

EARLIEST = date(2000, 1, 1)
Coverage = Literal["saved", "partial", "missing"]


class DayCoverage(TypedDict):
    day: str
    all: Coverage
    morning: Coverage
    evening: Coverage


def _segment(known: int, complete: int, target: int) -> Coverage:
    if target and complete == target:
        return "saved"
    return "partial" if known else "missing"


def gallery_calendar(
    archive: Archive, month: date, ratings: Sequence[str], *, today: date | None = None
) -> dict[str, object]:
    current = today or datetime.now(CHICAGO).date()
    last_day = current - timedelta(days=1)
    if month.day != 1 or not EARLIEST <= month <= last_day.replace(day=1):
        raise ValueError("Choose an available calendar month.")
    beginning = max(EARLIEST, month - timedelta(days=month.weekday()))
    ending = min(last_day, month - timedelta(days=month.weekday()) + timedelta(days=41))
    levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
    marks: list[DayCoverage] = []
    latest: dict[str, str] | None = None
    if levels:
        mask = ",".join("?" for _ in levels)
        by_day: dict[str, dict[str, Coverage]] = defaultdict(dict)
        with archive.connection() as db:
            db.execute("BEGIN")
            bind_archive_coverage(db)
            # The feed key starts with day. Neither query requires the artwork table.
            rows = db.execute(
                f"""SELECT day,segment,COUNT(*) known,
                    SUM(status='complete' AND archive_canonical(day,segment,start_ms,end_ms)) completed FROM feeds
                    WHERE day BETWEEN ? AND ? AND rating IN ({mask})
                    GROUP BY day,segment ORDER BY day""",  # noqa: S608 - placeholders only
                (beginning.isoformat(), ending.isoformat(), *levels),
            )
            for day, segment, known, complete in rows:
                by_day[day][segment] = _segment(known, complete, len(levels))
            saved = db.execute(
                f"""SELECT day,segment FROM feeds
                    WHERE day BETWEEN ? AND ? AND rating IN ({mask}) AND status='complete'
                    AND archive_canonical(day,segment,start_ms,end_ms)
                    GROUP BY day,segment HAVING COUNT(*)=? ORDER BY day DESC,segment LIMIT 2""",  # noqa: S608
                (EARLIEST.isoformat(), last_day.isoformat(), *levels, len(levels)),
            ).fetchall()
        if saved:
            first_day, first_period = saved[0]
            latest = {
                "day": first_day,
                "segment": "all" if len(saved) > 1 and saved[1][0] == first_day else first_period,
            }
        for day, windows in by_day.items():
            morning = windows.get("morning", "missing")
            evening = windows.get("evening", "missing")
            all_day: Coverage = "saved" if morning == evening == "saved" else "partial"
            marks.append({"day": day, "all": all_day, "morning": morning, "evening": evening})
    return {
        "month": month.isoformat()[:7],
        "today": current.isoformat(),
        "latest": latest,
        "days": marks,
    }
