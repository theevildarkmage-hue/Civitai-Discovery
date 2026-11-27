"""Bounded local health check and explicit, transactional repair of archive membership."""

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict

from .archive import ALL_RATINGS, CHICAGO, Archive, ArchiveError, Window

AUTHENTICATED_ARCHIVE = ("civitai-listing-v1", "legacy-v3-archive")
CHECK_SECONDS = 7.0


class IntegrityCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    day: date
    segment: Literal["all", "morning", "evening"]
    confirmed: bool


class FeedHealth(TypedDict):
    period: Literal["morning", "evening"]
    rating: int
    wrongBounds: bool
    invalidMemberships: int
    missingMemberships: int


class IntegrityReport(TypedDict):
    day: str
    segment: Literal["all", "morning", "evening"]
    feeds: list[FeedHealth]
    repaired: bool


@dataclass(frozen=True)
class IntegritySelection:
    day: date
    segment: Literal["all", "morning", "evening"]

    def windows(self) -> tuple[Window, ...]:
        now = datetime.now(CHICAGO)
        if not date(2000, 1, 1) <= self.day <= now.date():
            raise ValueError("Choose a finished Chicago period.")
        result = (
            (Window.on(self.day, "morning"), Window.on(self.day, "evening"))
            if self.segment == "all"
            else (Window.on(self.day, self.segment),)
        )
        if result[-1].end_ms > int(now.timestamp() * 1000):
            raise ValueError("Choose a finished Chicago period.")
        return result


class ArchiveIntegrity:
    def __init__(self, archive: Archive) -> None:
        self.archive = archive

    def check(self, selection: IntegritySelection, allowed: Callable[[], bool]) -> IntegrityReport:
        with self.archive.connection() as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            return self._inspect(db, selection, allowed, repair=False)

    def repair(self, selection: IntegritySelection, allowed: Callable[[], bool]) -> IntegrityReport:
        with self.archive.write() as db:
            return self._inspect(db, selection, allowed, repair=True)

    @staticmethod
    def _inspect(
        db: sqlite3.Connection,
        selection: IntegritySelection,
        allowed: Callable[[], bool],
        *,
        repair: bool,
    ) -> IntegrityReport:
        windows = selection.windows()
        deadline = time.monotonic() + CHECK_SECONDS
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10_000)
        feeds: list[FeedHealth] = []
        changed = False
        try:
            for window in windows:
                for rating in ALL_RATINGS:
                    if not allowed():
                        raise ArchiveError("The local archive session changed. Open Storage again.")
                    if reviewed := _feed(db, window, rating, repair):
                        if (
                            reviewed["wrongBounds"]
                            or reviewed["invalidMemberships"]
                            or reviewed["missingMemberships"]
                        ):
                            changed = changed or repair
                        feeds.append(reviewed)
            if not allowed():
                raise ArchiveError("The local archive session changed. Open Storage again.")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                raise ArchiveError("Archive check took too long. Check a single period.") from None
            raise
        finally:
            db.set_progress_handler(None, 0)
        return {
            "day": selection.day.isoformat(),
            "segment": selection.segment,
            "feeds": feeds,
            "repaired": changed,
        }


def _feed(db: sqlite3.Connection, window: Window, rating: int, repair: bool) -> FeedHealth | None:
    key = (window.day, window.segment, rating)
    receipt = db.execute(
        "SELECT start_ms,end_ms,status FROM feeds WHERE day=? AND segment=? AND rating=?",
        key,
    ).fetchone()
    if receipt is None:
        return None
    bounds = (window.start_ms, window.end_ms)
    wrong_bounds = tuple(receipt[:2]) != bounds
    # Membership is based on the canonical period, never the date range reported
    # by a stale receipt. Missing/unclassified metadata cannot attest a link.
    invalid = db.execute(
        """SELECT COUNT(*) FROM membership b LEFT JOIN metadata m ON m.id=b.image_id
        WHERE b.day=? AND b.segment=? AND b.rating=?
        AND (m.id IS NULL OR m.rating IS NOT b.rating OR m.created_ms<? OR m.created_ms>=?)""",
        (*key, *bounds),
    ).fetchone()[0]
    candidates = """
        SELECT m.id FROM metadata m
        WHERE m.rating=? AND m.created_ms>=? AND m.created_ms<? AND m.provenance IN (?,?)
        AND NOT EXISTS(SELECT 1 FROM membership b WHERE b.day=? AND b.segment=?
            AND b.rating=m.rating AND b.image_id=m.id)
    """
    params = (rating, *bounds, *AUTHENTICATED_ARCHIVE, window.day, window.segment)
    # Adding membership is safe only for records from a trusted archive source.
    # Never fabricate collection coverage, even if local artwork is present.
    missing = db.execute(f"SELECT COUNT(*) FROM ({candidates})", params).fetchone()[0]  # noqa: S608
    if repair and (wrong_bounds or invalid or missing):
        if invalid:
            db.execute(
                """DELETE FROM membership WHERE day=? AND segment=? AND rating=?
                AND NOT EXISTS(SELECT 1 FROM metadata m WHERE m.id=membership.image_id
                    AND m.rating=membership.rating AND m.created_ms>=? AND m.created_ms<?)""",
                (*key, *bounds),
            )
        if missing:
            db.execute(
                f"INSERT INTO membership SELECT ?,?,?,a.id FROM ({candidates}) a",  # noqa: S608
                (*key, *params),
            )
        if wrong_bounds:
            db.execute(
                "DELETE FROM observed_cursor WHERE day=? AND segment=? AND rating=?",
                key,
            )
            db.execute(
                """UPDATE feeds SET start_ms=?,end_ms=?,status='paused',cursor=NULL,
                pages=0,empty_runs=0,watermark=NULL,attempts=0,due=0,
                problem='coverage-unproven' WHERE day=? AND segment=? AND rating=?""",
                (*bounds, *key),
            )
    return {
        "period": window.segment,
        "rating": rating,
        "wrongBounds": wrong_bounds,
        "invalidMemberships": invalid,
        "missingMemberships": missing,
    }
