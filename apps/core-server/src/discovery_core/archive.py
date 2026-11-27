"""Versioned, single-writer metadata archive. Ordinary consumers never receive SQL handles."""

import json
import math
import re
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .archive_volume import suspicious_count

APP_ID = 0x43443430
SCHEMA_VERSION = 1
LEVELS = {"PG": 1, "PG-13": 2, "R": 4, "X": 8, "XXX": 16}
ALL_RATINGS = tuple(LEVELS.values())
CHICAGO = ZoneInfo("America/Chicago")
MAX_PAGE = 100
BACKUP_NAME = re.compile(r"snapshot-[a-f0-9]{32}\.sqlite")
LEGACY_RECEIPT_SCHEMA = """CREATE TABLE legacy_archive_receipts(
    source TEXT PRIMARY KEY, visited INTEGER NOT NULL, added INTEGER NOT NULL,
    existing INTEGER NOT NULL, skipped INTEGER NOT NULL, quarantined INTEGER NOT NULL,
    feeds INTEGER NOT NULL, memberships INTEGER NOT NULL
) STRICT"""

DDL = (
    """CREATE TABLE metadata (
        id INTEGER PRIMARY KEY CHECK(id > 0), created_ms INTEGER NOT NULL,
        creator TEXT, creator_id INTEGER, post_id INTEGER,
        media_type TEXT NOT NULL CHECK(media_type IN ('image','video','unknown')),
        rating INTEGER CHECK(rating IN (1,2,4,8,16)), thumbnail TEXT,
        availability TEXT NOT NULL CHECK(availability IN ('unknown','available','unavailable')),
        visual_hash TEXT, width INTEGER, height INTEGER, reactions INTEGER NOT NULL,
        base_model TEXT, model_versions TEXT NOT NULL, stats TEXT NOT NULL,
        provenance TEXT NOT NULL, observed_at INTEGER NOT NULL
    ) STRICT""",
    "CREATE INDEX metadata_created ON metadata(created_ms DESC,id DESC)",
    "CREATE INDEX metadata_rating_order ON metadata(rating,created_ms DESC,id DESC)",
    """CREATE TABLE feeds (
        day TEXT NOT NULL, segment TEXT NOT NULL CHECK(segment IN ('morning','evening')),
        rating INTEGER NOT NULL CHECK(rating IN (1,2,4,8,16)),
        start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
        status TEXT NOT NULL CHECK(status IN ('queued','partial','complete','paused')),
        cursor TEXT, pages INTEGER NOT NULL DEFAULT 0, empty_runs INTEGER NOT NULL DEFAULT 0,
        watermark INTEGER, attempts INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
        problem TEXT,
        PRIMARY KEY(day,segment,rating)
    ) STRICT""",
    """CREATE TABLE membership (
        day TEXT NOT NULL, segment TEXT NOT NULL, rating INTEGER NOT NULL,
        image_id INTEGER NOT NULL REFERENCES metadata(id),
        FOREIGN KEY (day,segment,rating) REFERENCES feeds(day,segment,rating),
        PRIMARY KEY(day,segment,rating,image_id)
    ) STRICT""",
    """CREATE TABLE observed_cursor (
        day TEXT NOT NULL, segment TEXT NOT NULL, rating INTEGER NOT NULL, cursor TEXT NOT NULL,
        FOREIGN KEY (day,segment,rating) REFERENCES feeds(day,segment,rating),
        PRIMARY KEY(day,segment,rating,cursor)
    ) STRICT""",
    """CREATE TABLE scheduler (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), last_trigger INTEGER NOT NULL
    ) STRICT""",
)

SAME_ARTWORK = """
    metadata.thumbnail IS excluded.thumbnail AND metadata.media_type=excluded.media_type
    AND metadata.rating IS excluded.rating AND metadata.creator_id IS excluded.creator_id
    AND metadata.creator IS excluded.creator
"""
PRESERVE_COUNTS = f"""
    ({SAME_ARTWORK})
    AND CASE WHEN json_valid(metadata.stats) THEN
        json_type(metadata.stats,'$._publicCountsAt')='integer' ELSE 0 END
    AND NOT COALESCE(
        json_type(excluded.stats,'$.likeCount')='integer'
        AND json_type(excluded.stats,'$.heartCount')='integer'
        AND json_type(excluded.stats,'$.laughCount')='integer'
        AND json_type(excluded.stats,'$.cryCount')='integer', 0)
"""
UPSERT = f"""INSERT INTO metadata VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET created_ms=excluded.created_ms, creator=excluded.creator,
    creator_id=excluded.creator_id, post_id=excluded.post_id, media_type=excluded.media_type,
    rating=excluded.rating, thumbnail=excluded.thumbnail, availability=excluded.availability,
    visual_hash=COALESCE(excluded.visual_hash,CASE WHEN {SAME_ARTWORK} THEN metadata.visual_hash END),
    width=COALESCE(excluded.width,CASE WHEN {SAME_ARTWORK} THEN metadata.width END),
    height=COALESCE(excluded.height,CASE WHEN {SAME_ARTWORK} THEN metadata.height END),
    reactions=CASE WHEN {PRESERVE_COUNTS} THEN metadata.reactions ELSE excluded.reactions END,
    base_model=COALESCE(excluded.base_model,CASE WHEN {SAME_ARTWORK} THEN metadata.base_model END),
    model_versions=excluded.model_versions,
    stats=CASE WHEN {PRESERVE_COUNTS} THEN metadata.stats ELSE excluded.stats END,
    provenance=excluded.provenance, observed_at=excluded.observed_at
    WHERE excluded.observed_at >= metadata.observed_at"""  # noqa: S608 - fixed predicates only
LINK_ARTWORK = """INSERT OR IGNORE INTO membership
    SELECT ?1,?2,?3,id FROM metadata WHERE id=?4 AND rating=?3
    AND created_ms>=?5 AND created_ms<?6"""


class ArchiveError(RuntimeError):
    pass


class CoverageError(ArchiveError):
    pass


class CollectionRetired(ArchiveError):
    pass


@dataclass(frozen=True)
class Window:
    day: str
    segment: Literal["morning", "evening"]
    start_ms: int
    end_ms: int

    @classmethod
    def on(cls, day: date, segment: Literal["morning", "evening"]) -> Window:
        start = datetime.combine(day, time(0 if segment == "morning" else 12), CHICAGO)
        end = (
            datetime.combine(day, time(12), CHICAGO)
            if segment == "morning"
            else datetime.combine(day + timedelta(days=1), time(0), CHICAGO)
        )
        return cls(
            day.isoformat(), segment, int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        )


def checked_ratings(ratings: tuple[int, ...]) -> tuple[int, ...]:
    if not ratings or any(
        type(rating) is not int or rating not in ALL_RATINGS for rating in ratings
    ):
        raise ValueError("Select supported collection ratings.")
    return tuple(dict.fromkeys(ratings))


def finished_windows(now: datetime, days: int = 3) -> list[Window]:
    if now.tzinfo is None or not 1 <= days <= 31:
        raise ValueError("Use an aware clock and a bounded lookback.")
    local = now.astimezone(CHICAGO)
    today = local.date()
    cutoff = int(now.timestamp() * 1000)
    result: list[Window] = []
    for offset in range(days, -1, -1):
        day = today - timedelta(days=offset)
        result.extend(
            w for w in (Window.on(day, "morning"), Window.on(day, "evening")) if w.end_ms <= cutoff
        )
    return result


@lru_cache(maxsize=2048)
def _canonical_bounds(day: str, segment: str) -> tuple[int, int] | None:
    try:
        parsed = date.fromisoformat(day)
        if parsed.isoformat() != day or segment not in ("morning", "evening"):
            return None
        window = Window.on(parsed, "morning" if segment == "morning" else "evening")
        return window.start_ms, window.end_ms
    except ValueError, OverflowError:
        return None


def canonical_receipt(day: str, segment: str, start_ms: int, end_ms: int) -> bool:
    return _canonical_bounds(day, segment) == (start_ms, end_ms)


def bind_archive_coverage(db: sqlite3.Connection) -> None:
    db.create_function("archive_canonical", 4, canonical_receipt, deterministic=True)


def merge_observed_artwork(
    db: sqlite3.Connection, rows: Sequence[Sequence[object]], identifiers: Sequence[int]
) -> None:
    """Keep the previous canonical membership only while its time and rating are current."""
    if not identifiers:
        return
    holes = ",".join("?" for _ in identifiers)
    select = f"SELECT id, rating, created_ms FROM metadata WHERE id IN ({holes})"  # noqa: S608
    prior = {row[0]: (row[1], row[2]) for row in db.execute(select, identifiers)}
    db.executemany(UPSERT, rows)
    if not prior:
        return
    retired: list[tuple[str, str, int, int]] = []
    for ident, rating, created_ms in db.execute(select, identifiers):
        previous = prior.get(ident)
        if previous is None or previous == (rating, created_ms) or previous[0] is None:
            continue
        try:
            created = datetime.fromtimestamp(previous[1] / 1000, CHICAGO)
            previous_window = Window.on(
                created.date(), "morning" if created.hour < 12 else "evening"
            )
        except ValueError, OSError, OverflowError:
            continue
        if (
            rating != previous[0]
            or not previous_window.start_ms <= created_ms < previous_window.end_ms
        ):
            retired.append((previous_window.day, previous_window.segment, previous[0], ident))
    if retired:
        db.executemany(
            "DELETE FROM membership WHERE day=? AND segment=? AND rating=? AND image_id=?",
            retired,
        )


@dataclass(frozen=True)
class Artwork:
    id: int
    created_ms: int
    creator: str | None = None
    creator_id: int | None = None
    post_id: int | None = None
    media_type: Literal["image", "video", "unknown"] = "unknown"
    rating: int | None = None
    thumbnail: str | None = None
    availability: Literal["unknown", "available", "unavailable"] = "unknown"
    visual_hash: str | None = None
    width: int | None = None
    height: int | None = None
    reactions: int = 0
    base_model: str | None = None
    model_versions: tuple[int, ...] = ()
    stats: tuple[tuple[str, int], ...] = ()

    def columns(self, provenance: str, observed_at: int) -> tuple[object, ...]:
        return (
            self.id,
            self.created_ms,
            self.creator,
            self.creator_id,
            self.post_id,
            self.media_type,
            self.rating,
            approved_preview(self.thumbnail),
            self.availability,
            self.visual_hash,
            self.width,
            self.height,
            self.reactions,
            self.base_model,
            json.dumps(self.model_versions, separators=(",", ":")),
            json.dumps(dict(self.stats), separators=(",", ":")),
            provenance,
            observed_at,
        )


def approved_preview(value: str | None) -> str | None:
    if value is None or len(value) > 2048 or "\\" in value or any(c.isspace() for c in value):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https"
            and url.netloc == "image.civitai.com"
            and not url.query
            and not url.fragment
            and url.path.startswith("/")
            and url.path != "/"
        ):
            return value
    except ValueError:
        return None
    return None


@dataclass(frozen=True)
class Feed:
    window: Window
    rating: int
    status: str
    cursor: str | None
    pages: int
    empty_runs: int
    watermark: int | None
    attempts: int

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.window.day, self.window.segment, self.rating)


class Archive:
    def __init__(self, path: Path):
        if sqlite3.sqlite_version_info < (3, 51, 3):
            raise ArchiveError("SQLite 3.51.3 or newer is required for this WAL archive.")
        self.path = path
        self.writing = threading.RLock()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.writing, self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            identity = db.execute("PRAGMA application_id").fetchone()[0]
            if version > SCHEMA_VERSION or (version and identity != APP_ID):
                raise ArchiveError("This archive is not supported by this build.")
            if not version:
                if identity or db.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone():
                    raise ArchiveError("This file is not a Discovery archive.")
                db.execute("BEGIN IMMEDIATE")
                try:
                    for statement in DDL:
                        db.execute(statement)
                    db.execute("PRAGMA application_id = 1128543280")
                    db.execute("PRAGMA user_version = 1")
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ArchiveError("A local filesystem with working SQLite WAL is required.")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=1.5, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self.writing, self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def queue(
        self,
        windows: Sequence[Window],
        *,
        explicit: bool = False,
        ratings: tuple[int, ...] = ALL_RATINGS,
        receipt: int | None = None,
    ) -> int:
        selected = checked_ratings(ratings)
        rows = [
            (w.day, w.segment, level, w.start_ms, w.end_ms) for w in windows for level in selected
        ]
        with self.write() as db:
            db.executemany(
                """INSERT OR IGNORE INTO feeds(day,segment,rating,start_ms,end_ms,status)
                VALUES (?,?,?,?,?,'queued')""",
                rows,
            )
            added = db.total_changes
            if explicit:
                keys = {(w.day, w.segment, level) for w in windows for level in selected}
                db.executemany(
                    """DELETE FROM observed_cursor WHERE (day,segment,rating)=(?1,?2,?3)
                    AND EXISTS(SELECT 1 FROM feeds WHERE (day,segment,rating)=(?1,?2,?3)
                    AND status IN ('partial','paused') AND problem='retired-listing-cursor')""",
                    keys,
                )
                db.executemany(
                    """UPDATE feeds SET status='queued',due=0,attempts=0,
                    cursor=CASE WHEN problem='retired-listing-cursor' THEN NULL ELSE cursor END,
                    watermark=CASE WHEN problem='retired-listing-cursor' THEN NULL ELSE watermark END,
                    empty_runs=CASE WHEN problem='retired-listing-cursor' THEN 0 ELSE empty_runs END,
                    problem=NULL
                    WHERE day=? AND segment=? AND rating=? AND status IN ('partial','paused')""",
                    keys,
                )
            if receipt is not None:
                db.execute("INSERT OR REPLACE INTO scheduler VALUES (1,?)", (receipt,))
            return added

    def due(
        self,
        now: int,
        *,
        ratings: tuple[int, ...] = ALL_RATINGS,
        windows: tuple[Window, ...] | None = None,
    ) -> Feed | None:
        selected = checked_ratings(ratings)
        rating_params = ",".join("?" for _ in selected)
        if windows is not None and not windows:
            return None
        target = ""
        keys = []
        if windows:
            if len(windows) > 8:
                raise ValueError("Too many manual collection windows.")
            target = " AND (day,segment) IN (" + ",".join("(?,?)" for _ in windows) + ")"
            keys = [value for window in windows for value in (window.day, window.segment)]
        with self.connection() as db:
            bind_archive_coverage(db)
            row = db.execute(
                f"""SELECT * FROM feeds WHERE status IN ('queued','partial') AND due<=?
                AND archive_canonical(day,segment,start_ms,end_ms)
                AND rating IN ({rating_params}) {target} ORDER BY start_ms,rating LIMIT 1""",  # noqa: S608
                (now, *selected, *keys),
            ).fetchone()
        if row is None:
            return None
        return Feed(
            Window(row["day"], row["segment"], row["start_ms"], row["end_ms"]),
            row["rating"],
            row["status"],
            row["cursor"],
            row["pages"],
            row["empty_runs"],
            row["watermark"],
            row["attempts"],
        )

    def scheduled(self, now: int, interval_hours: int) -> bool:
        last = self.last_trigger()
        return last is None or now - last >= interval_hours * 3600

    def last_trigger(self) -> int | None:
        with self.connection() as db:
            row = db.execute("SELECT last_trigger FROM scheduler WHERE singleton=1").fetchone()
            return int(row[0]) if row else None

    def collection_progress(self, now: int, ratings: tuple[int, ...]) -> dict[str, object]:
        selected = frozenset(checked_ratings(ratings))
        with self.connection() as db:
            db.create_function("chosen", 1, lambda level: level in selected, deterministic=True)
            row = db.execute(
                """SELECT
                COALESCE(SUM(status IN ('queued','partial')),0) AS pending,
                COALESCE(SUM(status='paused'),0) AS paused,
                COALESCE(SUM(CASE WHEN status IN ('queued','partial') THEN pages ELSE 0 END),0)
                    AS pages,
                MIN(CASE WHEN status='partial' AND attempts>0 AND due>? THEN due END) AS retry
                FROM feeds WHERE chosen(rating)""",
                (now,),
            ).fetchone()
        return {
            "pending": int(row["pending"]),
            "paused": int(row["paused"]),
            "pages": int(row["pages"]),
            "retryAt": row["retry"],
        }

    def mark_trigger(self, now: int) -> None:
        with self.write() as db:
            db.execute("INSERT OR REPLACE INTO scheduler VALUES (1,?)", (now,))

    def pause(self) -> int:
        with self.write() as db:
            return db.execute(
                """UPDATE feeds SET status='paused' WHERE status IN ('queued','partial')"""
            ).rowcount

    def retry(
        self,
        feed: Feed,
        due: int,
        problem: str,
        *,
        paused: bool = False,
        restart: bool = False,
    ) -> None:
        with self.write() as db:
            updated = db.execute(
                """UPDATE feeds SET status=?,due=?,attempts=attempts+1,problem=?,
                   cursor=CASE WHEN ? THEN NULL ELSE cursor END,
                   watermark=CASE WHEN ? THEN NULL ELSE watermark END,
                   empty_runs=CASE WHEN ? THEN 0 ELSE empty_runs END
                WHERE day=? AND segment=? AND rating=? AND status IN ('queued','partial')
                AND cursor IS ? AND pages=? AND attempts=? AND start_ms=? AND end_ms=?""",
                (
                    "paused" if paused else "partial",
                    due,
                    problem,
                    restart,
                    restart,
                    restart,
                    *feed.key,
                    feed.cursor,
                    feed.pages,
                    feed.attempts,
                    feed.window.start_ms,
                    feed.window.end_ms,
                ),
            )
            if updated.rowcount and restart:
                db.execute(
                    "DELETE FROM observed_cursor WHERE day=? AND segment=? AND rating=?", feed.key
                )

    def commit_page(
        self,
        feed: Feed,
        artwork: Sequence[Artwork],
        cursor: str | None,
        *,
        observed_at: int,
        ordered: bool,
        covered: bool,
        still_authorized: Callable[[], bool] | None = None,
        verify_volume: bool = False,
        peer_archive: Archive | None = None,
    ) -> bool:
        if not canonical_receipt(
            feed.window.day, feed.window.segment, feed.window.start_ms, feed.window.end_ms
        ):
            raise CoverageError("invalid-feed-window")
        if len(artwork) > MAX_PAGE:
            raise CoverageError("page-limit")
        if not ordered or any(
            x.created_ms < y.created_ms for x, y in zip(artwork, artwork[1:], strict=False)
        ):
            raise CoverageError("page-order")
        oldest = artwork[-1].created_ms if artwork else None
        if artwork and feed.watermark is not None and artwork[0].created_ms > feed.watermark:
            raise CoverageError("changed-order")
        in_window = [
            x for x in artwork if feed.window.start_ms <= x.created_ms < feed.window.end_ms
        ]
        # A nullable cursor is not proof of coverage: only traversal across the lower bound is.
        complete = covered and any(
            row.rating == feed.rating and row.created_ms < feed.window.start_ms for row in artwork
        )
        empty_runs = 0 if artwork else feed.empty_runs + 1
        if empty_runs >= 3:
            raise CoverageError("empty-pages")
        if cursor is not None and (not cursor or len(cursor) > 1024 or not cursor.isprintable()):
            raise CoverageError("invalid-cursor")
        with self.write() as db:
            fresh = db.execute(
                """SELECT status,cursor,pages,attempts,start_ms,end_ms
                FROM feeds WHERE day=? AND segment=? AND rating=?""",
                feed.key,
            ).fetchone()
            if (
                fresh is None
                or fresh["status"] not in ("queued", "partial")
                or tuple(fresh[1:])
                != (
                    feed.cursor,
                    feed.pages,
                    feed.attempts,
                    feed.window.start_ms,
                    feed.window.end_ms,
                )
            ):
                return False
            if cursor and not complete:
                if not db.execute(
                    "INSERT OR IGNORE INTO observed_cursor VALUES (?,?,?,?)", (*feed.key, cursor)
                ).rowcount:
                    raise CoverageError("repeated-cursor")
            identifiers = tuple(dict.fromkeys(row.id for row in in_window))
            merge_observed_artwork(
                db,
                [row.columns("civitai-listing-v1", observed_at) for row in in_window],
                identifiers,
            )
            db.executemany(
                LINK_ARTWORK,
                [
                    (*feed.key, ident, feed.window.start_ms, feed.window.end_ms)
                    for ident in identifiers
                ],
            )
            if complete and verify_volume:
                if peer_archive is not None and peer_archive is not self:
                    with peer_archive.connection() as peer_db:
                        bind_archive_coverage(peer_db)
                        suspicious = suspicious_count(db, peer_db, feed.key)
                else:
                    bind_archive_coverage(db)
                    suspicious = suspicious_count(db, db, feed.key)
                if suspicious:
                    db.execute(
                        "DELETE FROM observed_cursor WHERE day=? AND segment=? AND rating=?",
                        feed.key,
                    )
                    delay = min(6 * 3600, 30 * 60 * (2 ** min(5, feed.attempts)))
                    db.execute(
                        """UPDATE feeds SET status='partial',cursor=NULL,pages=pages+1,empty_runs=0,
                        watermark=NULL,attempts=attempts+1,due=?,problem='capture-volume-unverified'
                        WHERE day=? AND segment=? AND rating=?""",
                        (observed_at + delay, *feed.key),
                    )
                    if still_authorized is not None and not still_authorized():
                        raise CollectionRetired("Collection scope changed before checkpointing.")
                    return False
            status = "complete" if complete else "partial"
            if not complete and cursor is None:
                status = "paused"
            db.execute(
                """UPDATE feeds SET status=?,cursor=?,pages=pages+1,empty_runs=?,watermark=?,
                attempts=0,due=0,problem=? WHERE day=? AND segment=? AND rating=?""",
                (
                    status,
                    cursor if cursor is not None or complete else feed.cursor,
                    empty_runs,
                    oldest if oldest is not None and status != "paused" else feed.watermark,
                    "coverage-unproven" if status == "paused" else None,
                    *feed.key,
                ),
            )
            if still_authorized is not None and not still_authorized():
                raise CollectionRetired("Collection scope changed before checkpointing.")
        return complete

    def overview(self, *, ratings: tuple[int, ...] = ALL_RATINGS) -> dict[str, object]:
        selected = frozenset(checked_ratings(ratings))
        with self.connection() as db:
            db.execute("BEGIN")
            db.create_function(
                "selected_rating", 1, lambda rating: rating in selected, deterministic=True
            )
            bind_archive_coverage(db)
            count = db.execute("SELECT count(*) FROM metadata").fetchone()[0]
            days = db.execute(
                """SELECT day, SUM(chosen) AS feeds,
                SUM(chosen AND status='complete' AND archive_canonical(day,segment,start_ms,end_ms)) AS complete,
                SUM(chosen AND status='paused') AS paused, SUM(chosen * pages) AS pages,
                SUM(chosen AND NOT archive_canonical(day,segment,start_ms,end_ms)) AS badBounds
                FROM (SELECT *, selected_rating(rating) AS chosen FROM feeds)
                GROUP BY day ORDER BY day DESC LIMIT 31"""
            ).fetchall()
            summaries = [
                {
                    **{key: day[key] for key in ("day", "feeds", "complete", "paused", "pages")},
                    "dayComplete": day["complete"] == 2 * len(selected),
                }
                for day in days
            ]
            failed = db.execute(
                """SELECT DISTINCT problem FROM feeds WHERE problem IS NOT NULL
                AND selected_rating(rating) ORDER BY problem LIMIT 10"""
            ).fetchall()
            notices = [r[0] for r in failed]
            if any(day["badBounds"] for day in days):
                notices.insert(0, "coverage-bounds")
            return {"records": count, "days": summaries, "notices": notices}

    def previews(
        self,
        ratings: Sequence[str],
        *,
        before: tuple[int, int] | None = None,
        limit: int = 50,
        permitted: Callable[[int, int | None, str | None], bool] | None = None,
    ) -> list[dict[str, object]]:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
            raise ValueError("Limit must be 1–100.")
        levels = tuple(set(LEVELS[r] for r in ratings))
        if not levels:
            return []
        predicates = ",".join("?" for _ in levels)
        threshold = before if before else (2**63 - 1, 2**63 - 1)
        query = f"""SELECT id,created_ms,creator,media_type,rating,thumbnail,availability
          FROM metadata WHERE rating IN ({predicates}) AND media_type IN ('image','video')
          AND availability='available' AND thumbnail IS NOT NULL AND (created_ms,id) < (?,?)
          AND archive_permitted(id,creator_id,creator)
          ORDER BY created_ms DESC,id DESC LIMIT ?"""  # noqa: S608 - placeholders only
        with self.connection() as db:
            db.create_function(
                "archive_permitted",
                3,
                permitted or (lambda _id, _author, _name: True),
                deterministic=True,
            )
            return [dict(row) for row in db.execute(query, (*levels, *threshold, limit))]

    def retention_preview(self, before: date) -> int:
        cutoff = int(datetime.combine(before, time(0), CHICAGO).timestamp() * 1000)
        with self.connection() as db:
            row = db.execute(
                "SELECT count(*) FROM metadata WHERE created_ms<?", (cutoff,)
            ).fetchone()
            return int(row[0])


def unix_milliseconds(value: object) -> int:
    if not isinstance(value, str) or len(value) > 64:
        raise CoverageError("timestamp-missing")
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None or not 2000 <= stamp.year <= 2199:
            raise ValueError
        return math.floor(stamp.astimezone(UTC).timestamp() * 1000)
    except ValueError, OverflowError:
        raise CoverageError("timestamp-invalid") from None
