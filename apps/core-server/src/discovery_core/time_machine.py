"""Owner-scoped oldest-first creator walks, independent from daily archive coverage."""

import json
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .archive import LEVELS, Artwork, approved_preview
from .content_policy import Audience
from .media_availability import MissingArtwork

APP_ID = 0x4344544D
PAGE_SIZE = 12
MAX_PAGE_ITEMS = 100
MAX_OFFSET = 12_000


class HistoryConflict(ValueError):
    pass


class HistoryCreatorUnavailable(HistoryConflict):
    pass


def artwork_day(created_ms: int) -> str | None:
    try:
        return datetime.fromtimestamp(created_ms / 1000, UTC).date().isoformat()
    except ValueError, OverflowError, OSError:
        return None


@dataclass(frozen=True)
class HistoryCursor:
    owner: int
    creator: int
    name: str
    cursor: str | None
    finished: bool
    pages: int


class TimeMachine:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            identity = db.execute("PRAGMA application_id").fetchone()[0]
            if (version, identity) not in ((0, 0), (1, APP_ID)):
                raise ValueError("Unknown Time Machine data format.")
            if not version:
                if db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone() is not None:
                    raise ValueError("Unrecognized Time Machine data file.")
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE progress(
                    owner INTEGER NOT NULL, creator INTEGER NOT NULL, name TEXT NOT NULL,
                    cursor TEXT, finished INTEGER NOT NULL DEFAULT 0,
                    pages INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0,
                    advanced INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(owner,creator)
                ) STRICT""")
                db.execute("""CREATE TABLE walk(
                    owner INTEGER NOT NULL, creator INTEGER NOT NULL, id INTEGER NOT NULL,
                    position INTEGER NOT NULL, created INTEGER NOT NULL, rating INTEGER,
                    media TEXT NOT NULL, availability TEXT NOT NULL, thumbnail TEXT,
                    PRIMARY KEY(owner, creator, id), UNIQUE(owner,creator,position),
                    FOREIGN KEY(owner,creator) REFERENCES progress(owner,creator)
                ) STRICT""")
                db.execute("""CREATE TABLE cursors(
                    owner INTEGER NOT NULL, creator INTEGER NOT NULL, cursor TEXT NOT NULL,
                    PRIMARY KEY(owner,creator,cursor),
                    FOREIGN KEY(owner,creator) REFERENCES progress(owner,creator)
                ) STRICT""")
                db.execute("""CREATE TABLE deferred(
                    owner INTEGER NOT NULL, creator INTEGER NOT NULL, until_at INTEGER NOT NULL,
                    PRIMARY KEY(owner,creator)
                ) STRICT""")
                db.execute(f"PRAGMA application_id={APP_ID}")
                db.execute("PRAGMA user_version=1")
                db.commit()
            db.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise ValueError("Invalid Time Machine storage path.")
        with closing(sqlite3.connect(self.path, timeout=1.5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    def checkpoint(self, owner: int, creator: int) -> HistoryCursor | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM progress WHERE owner=? AND creator=?", (owner, creator)
            ).fetchone()
        return (
            HistoryCursor(
                owner, creator, row["name"], row["cursor"], bool(row["finished"]), row["pages"]
            )
            if row
            else None
        )

    def put(
        self,
        check: HistoryCursor,
        items: Sequence[Artwork],
        successor: str | None,
    ) -> int:
        if (
            check.finished
            or not 1 <= check.owner <= 2**53 - 1
            or not 1 <= check.creator <= 2**53 - 1
            or not check.name
            or len(check.name) > 200
            or not check.name.isprintable()
            or len(items) > MAX_PAGE_ITEMS
            or successor is not None
            and (not successor or len(successor) > 1024 or not successor.isprintable())
        ):
            raise HistoryConflict("Invalid history page.")
        rows = [(item.created_ms, item.id) for item in items]
        if rows != sorted(rows) or any(
            item.creator_id != check.creator
            if item.creator_id is not None
            else item.creator is None or item.creator.casefold() != check.name.casefold()
            for item in items
        ):
            raise HistoryConflict("Provider did not return this creator in oldest-first order.")

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key = (check.owner, check.creator)
            previous = db.execute(
                "SELECT * FROM progress WHERE owner=? AND creator=?", key
            ).fetchone()
            current = (previous["pages"], previous["cursor"]) if previous else (0, None)
            if (
                current != (check.pages, check.cursor)
                or previous is not None
                and previous["finished"]
            ):
                raise HistoryConflict("Time Machine page changed.")
            db.execute(
                "INSERT OR IGNORE INTO progress(owner,creator,name) VALUES(?,?,?)",
                (*key, check.name),
            )
            if successor is not None:
                try:
                    db.execute("INSERT INTO cursors VALUES(?,?,?)", (*key, successor))
                except sqlite3.IntegrityError as error:
                    raise HistoryConflict("Provider repeated its Time Machine cursor.") from error
            tail = db.execute(
                "SELECT position,created,id FROM walk WHERE owner=? AND creator=? ORDER BY position DESC LIMIT 1",
                key,
            ).fetchone()
            position = tail["position"] if tail else 0
            boundary = (tail["created"], tail["id"]) if tail else None
            prepared: list[tuple[object, ...]] = []
            for item in items:
                if db.execute(
                    "SELECT 1 FROM walk WHERE owner=? AND creator=? AND id=?", (*key, item.id)
                ).fetchone():
                    continue
                if boundary is not None and (item.created_ms, item.id) <= boundary:
                    raise HistoryConflict("History did not advance monotonically.")
                if any(row[2] == item.id for row in prepared):
                    continue
                position += 1
                prepared.append(
                    (
                        *key,
                        item.id,
                        position,
                        item.created_ms,
                        item.rating,
                        item.media_type,
                        item.availability,
                        approved_preview(item.thumbnail),
                    )
                )
            if successor is not None and not prepared:
                raise HistoryConflict("Nonterminal history page did not advance.")
            db.executemany("INSERT INTO walk VALUES(?,?,?,?,?,?,?,?,?)", prepared)
            db.execute(
                """UPDATE progress SET name=?,cursor=?,finished=?,pages=pages+1
                   WHERE owner=? AND creator=?""",
                (check.name, successor, successor is None, *key),
            )
            return len(prepared)

    @staticmethod
    def _guard(db: sqlite3.Connection, ratings: Sequence[str], audience: Audience | None) -> None:
        levels = {LEVELS[rating] for rating in ratings}
        db.create_function(
            "walk_visible",
            4,
            lambda ident, creator, name, rating: (
                rating in levels and (audience is None or audience.allows(ident, creator, name))
            ),
            deterministic=True,
        )

    @staticmethod
    def _playable(db: sqlite3.Connection, missing: frozenset[MissingArtwork]) -> None:
        db.create_function(
            "walk_playable",
            3,
            lambda ident, url, kind: (ident, url, kind) not in missing,
            deterministic=True,
        )

    def cards(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        offset: int,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> dict[str, object]:
        if not 0 <= offset <= MAX_OFFSET or len(followed) > 50_000:
            raise ValueError("Invalid Time Machine selection.")
        with self.connect() as db:
            self._guard(db, ratings, audience)
            self._playable(db, missing)
            rows = db.execute(
                """SELECT p.creator,p.name,p.finished,p.advanced,
                w.id,w.media,w.thumbnail IS NOT NULL AS preview,w.position,w.created
                FROM progress p JOIN walk w ON w.owner=p.owner AND w.creator=p.creator
                AND w.position = (
                    SELECT position FROM walk a WHERE a.owner=p.owner AND a.creator=p.creator
                    AND a.position > p.position AND a.availability='available'
                    AND a.media IN ('image','video') AND walk_visible(a.id,p.creator,p.name,a.rating)
                    AND walk_playable(a.id,a.thumbnail,a.media)
                    ORDER BY position LIMIT 1
                ) WHERE p.owner=? AND p.creator IN (SELECT value FROM json_each(?))
                ORDER BY p.advanced,p.name COLLATE NOCASE,p.creator LIMIT ? OFFSET ?""",
                (owner, json.dumps(sorted(followed)), PAGE_SIZE + 1, offset),
            ).fetchall()
            checks = db.execute(
                """SELECT count(*) FROM progress WHERE owner=?
                AND creator IN (SELECT value FROM json_each(?)) AND pages>0""",
                (owner, json.dumps(sorted(followed))),
            ).fetchone()[0]
            counts = {
                row["creator"]: (row["known"], row["seen"])
                for row in db.execute(
                    """SELECT p.creator,count(*) AS known,sum(w.position<=p.position) AS seen
                    FROM progress p JOIN walk w ON w.owner=p.owner AND w.creator=p.creator
                    WHERE p.owner=? AND p.creator IN (SELECT value FROM json_each(?))
                    AND w.availability='available' AND w.media IN ('image','video')
                    AND walk_visible(w.id,p.creator,p.name,w.rating)
                    AND walk_playable(w.id,w.thumbnail,w.media)
                    GROUP BY p.creator""",
                    (owner, json.dumps([row["creator"] for row in rows[:PAGE_SIZE]])),
                )
            }
        return {
            "followed": len(followed),
            "prepared": checks,
            "offset": offset,
            "pageSize": PAGE_SIZE,
            "hasNext": len(rows) > PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET,
            "cards": [
                {
                    "id": row["id"],
                    "creator": row["name"],
                    "media_type": row["media"],
                    "hasMedia": bool(row["preview"]),
                    "complete": bool(row["finished"]),
                    "createdDay": artwork_day(row["created"]),
                    "knownCount": counts[row["creator"]][0],
                    "seenCount": counts[row["creator"]][1],
                }
                for row in rows[:PAGE_SIZE]
            ],
        }

    def defer(self, owner: int, creator: int) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO deferred VALUES(?,?,?) ON CONFLICT(owner,creator)
                   DO UPDATE SET until_at=excluded.until_at""",
                (owner, creator, int(time.time()) + 600),
            )

    def todo(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        limit: int,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> tuple[int, ...]:
        if not 1 <= limit <= MAX_PAGE_ITEMS or len(followed) > 50_000:
            raise ValueError("Invalid Time Machine queue.")
        with self.connect() as db:
            self._guard(db, ratings, audience)
            self._playable(db, missing)
            return tuple(
                row[0]
                for row in db.execute(
                    """SELECT f.value FROM json_each(?) f
                    LEFT JOIN progress p ON p.owner=? AND p.creator=f.value
                    LEFT JOIN deferred d ON d.owner=? AND d.creator=f.value
                    WHERE (d.until_at IS NULL OR d.until_at<=?)
                    AND (p.creator IS NULL OR (p.finished=0 AND NOT EXISTS (
                        SELECT 1 FROM walk a WHERE a.owner=p.owner AND a.creator=p.creator
                        AND a.position>p.position AND a.availability='available'
                        AND a.media IN ('image','video') AND walk_visible(a.id,p.creator,p.name,a.rating)
                        AND walk_playable(a.id,a.thumbnail,a.media)
                    )))
                    ORDER BY p.pages IS NOT NULL,p.advanced,f.value LIMIT ?""",
                    (json.dumps(sorted(followed)), owner, owner, int(time.time()), limit),
                )
            )

    def pending_tags(
        self, owner: int, followed: frozenset[int], ratings: Sequence[str], audience: Audience
    ) -> tuple[int, ...]:
        if not audience.needs_tag_evidence:
            return ()
        levels = {LEVELS[rating] for rating in ratings}
        with self.connect() as db:
            db.create_function(
                "walk_needs_tags",
                4,
                lambda ident, creator, name, rating: (
                    rating in levels
                    and audience.can_check(ident)
                    and audience.allows(ident, creator, name, skip_tags=True)
                ),
                deterministic=True,
            )
            return tuple(
                row[0]
                for row in db.execute(
                    """SELECT w.id FROM walk w JOIN progress p ON p.owner=w.owner AND p.creator=w.creator
                       WHERE w.owner=? AND w.position>p.position AND w.availability='available'
                       AND w.media IN ('image','video') AND p.creator IN (SELECT value FROM json_each(?))
                       AND walk_needs_tags(w.id,p.creator,p.name,w.rating)
                       ORDER BY w.position,p.advanced,w.id LIMIT 240""",
                    (owner, json.dumps(sorted(followed))),
                )
            )

    def artwork(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        artwork: int,
    ) -> sqlite3.Row | None:
        candidates = self.artworks(owner, followed, ratings, audience, (artwork,))
        return candidates[0] if candidates else None

    def artworks(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        artworks: Sequence[int],
    ) -> list[sqlite3.Row]:
        if not artworks:
            return []
        if len(artworks) > PAGE_SIZE:
            raise ValueError("Too many history artwork targets.")
        with self.connect() as db:
            self._guard(db, ratings, audience)
            return db.execute(
                """SELECT w.id,w.media,w.thumbnail,p.name,p.creator,w.position FROM walk w
                JOIN progress p ON p.owner=w.owner AND p.creator=w.creator
                WHERE w.owner=? AND w.id IN (SELECT value FROM json_each(?))
                AND w.creator IN (SELECT value FROM json_each(?))
                AND w.availability='available' AND w.media IN ('image','video')
                AND walk_visible(w.id,p.creator,p.name,w.rating)
                GROUP BY w.id HAVING count(*)=1 ORDER BY w.id""",
                (owner, json.dumps(artworks), json.dumps(sorted(followed))),
            ).fetchall()

    def search(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        phrase: str,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> list[dict[str, object]]:
        needle = phrase.strip().casefold()
        if not needle:
            return []
        with self.connect() as db:
            self._guard(db, ratings, audience)
            self._playable(db, missing)
            db.create_function("walk_name", 1, str.casefold, deterministic=True)
            rows = db.execute(
                """WITH matches AS (
                    SELECT p.owner,p.creator,p.name,p.position,p.finished FROM progress p
                    WHERE p.owner=? AND p.creator IN (SELECT value FROM json_each(?))
                    AND instr(walk_name(p.name),?) > 0 AND EXISTS (
                        SELECT 1 FROM walk w WHERE w.owner=p.owner AND w.creator=p.creator
                        AND w.availability='available' AND w.media IN ('image','video')
                        AND walk_visible(w.id,p.creator,p.name,w.rating)
                        AND walk_playable(w.id,w.thumbnail,w.media)
                    ) ORDER BY instr(walk_name(p.name),?) != 1,walk_name(p.name),p.creator LIMIT 12
                ) SELECT p.creator,p.name,p.finished,count(*) AS known,
                    coalesce(sum(w.position<=p.position),0) AS seen
                FROM matches p JOIN walk w ON w.owner=p.owner AND w.creator=p.creator
                WHERE w.availability='available' AND w.media IN ('image','video')
                    AND walk_visible(w.id,p.creator,p.name,w.rating)
                    AND walk_playable(w.id,w.thumbnail,w.media)
                GROUP BY p.creator,p.name,p.finished
                ORDER BY instr(walk_name(p.name),?) != 1,walk_name(p.name),p.creator""",
                (owner, json.dumps(sorted(followed)), needle, needle, needle),
            ).fetchall()
        return [
            {
                "id": row["creator"],
                "name": row["name"],
                "knownCount": row["known"],
                "seenCount": row["seen"],
                "complete": bool(row["finished"]),
            }
            for row in rows
        ]

    def creator_page(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        creator: int,
        after: int | None,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> dict[str, object]:
        if creator not in followed:
            raise HistoryCreatorUnavailable("Creator history is unavailable.")
        with self.connect() as db:
            self._guard(db, ratings, audience)
            self._playable(db, missing)
            p = db.execute(
                "SELECT name,position,finished FROM progress WHERE owner=? AND creator=?",
                (owner, creator),
            ).fetchone()
            if p is None:
                raise HistoryCreatorUnavailable("Creator history is unavailable.")
            targets = (owner, creator, p["name"])
            total, past = db.execute(
                """SELECT count(*),coalesce(sum(position<=?),0) FROM walk
                   WHERE owner=? AND creator=? AND availability='available'
                   AND media IN ('image','video') AND walk_visible(id,creator,?,rating)
                   AND walk_playable(id,thumbnail,media)""",
                (p["position"], *targets),
            ).fetchone()
            rows = db.execute(
                """SELECT id,position,media,thumbnail IS NOT NULL AS preview,created FROM walk
                WHERE owner=? AND creator=? AND availability='available'
                AND media IN ('image','video') AND walk_visible(id,creator,?,rating)
                AND walk_playable(id,thumbnail,media)
                AND position>? ORDER BY position LIMIT ?""",
                (*targets, p["position"] if after is None else after, PAGE_SIZE + 1),
            ).fetchall()
        return {
            "name": p["name"] if total else None,
            "knownCount": total,
            "seenCount": past,
            "hasNext": len(rows) > PAGE_SIZE,
            "complete": bool(p["finished"]),
            "nextAfter": rows[PAGE_SIZE - 1]["position"] if len(rows) > PAGE_SIZE else None,
            "cards": [
                {
                    "id": row["id"],
                    "creator": p["name"],
                    "media_type": row["media"],
                    "hasMedia": bool(row["preview"]),
                    "complete": bool(p["finished"]),
                    "createdDay": artwork_day(row["created"]),
                    "historyPosition": row["position"],
                }
                for row in rows[:PAGE_SIZE]
            ],
        }

    def advance(
        self,
        owner: int,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        artwork: int,
        selected_creator: int | None = None,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> bool:
        if selected_creator is not None and selected_creator not in followed:
            return False
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db, ratings, audience)
            self._playable(db, missing)
            row = db.execute(
                """SELECT p.creator, w.id,w.position FROM progress p
                JOIN walk w ON w.owner=p.owner AND w.creator=p.creator AND w.id=?
                WHERE p.owner=? AND p.creator IN (SELECT value FROM json_each(?))
                AND walk_playable(w.id,w.thumbnail,w.media)
                AND ((? IS NOT NULL AND p.creator=? AND w.position>p.position
                    AND w.availability='available' AND w.media IN ('image','video')
                    AND walk_visible(w.id,p.creator,p.name,w.rating))
                OR (? IS NULL AND w.position=(
                    SELECT position FROM walk a WHERE a.owner=p.owner AND a.creator=p.creator
                    AND a.position>p.position AND a.availability='available'
                    AND a.media IN ('image','video') AND walk_visible(a.id,p.creator,p.name,a.rating)
                    AND walk_playable(a.id,a.thumbnail,a.media)
                    ORDER BY position LIMIT 1
                )))""",
                (
                    artwork,
                    owner,
                    json.dumps(sorted(followed)),
                    selected_creator,
                    selected_creator,
                    selected_creator,
                ),
            ).fetchone()
            if row is None:
                return False
            db.execute(
                "UPDATE progress SET position=?,advanced=? WHERE owner=? AND creator=?",
                (row["position"], time.time_ns(), owner, row["creator"]),
            )
            return True
