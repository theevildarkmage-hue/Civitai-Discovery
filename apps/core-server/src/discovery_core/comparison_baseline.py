"""Bounded comparison sample, deduplicated across owner-approved ranking refreshes."""

import sqlite3
import time
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .social_gateway import SocialError

APPLICATION_ID = 0x43444241
DB_PAGES = 16_384
MAX_SAMPLE = 40_000
MAX_LABELS = 25_000
MAX_BATCH = 1_000


@dataclass(frozen=True)
class Baseline:
    sampled: int
    counts: dict[str, int]
    clipped: bool


class ComparisonBaseline:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise SocialError("snapshot-path")
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(f"PRAGMA max_page_count={DB_PAGES}")
            due = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() >= due), 10_000)
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                db.execute("BEGIN IMMEDIATE")
                app = db.execute("PRAGMA application_id").fetchone()[0]
                if app not in (0, APPLICATION_ID):
                    raise SocialError("snapshot-shape")
                if app == 0:
                    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                        raise SocialError("snapshot-shape")
                    db.execute(
                        "CREATE TABLE seen(owner INTEGER,rating INTEGER,id INTEGER,PRIMARY KEY(owner,rating,id)) STRICT"
                    )
                    db.execute(
                        "CREATE TABLE counts(owner INTEGER,rating INTEGER,name TEXT,n INTEGER,PRIMARY KEY(owner,rating,name)) STRICT"
                    )
                    db.execute(
                        "CREATE TABLE samples(owner INTEGER,rating INTEGER,generation TEXT,PRIMARY KEY(owner,rating)) STRICT"
                    )
                    db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            yield db

    @staticmethod
    def _read(db: sqlite3.Connection, owner: int, rating: int, clipped: bool = False) -> Baseline:
        sampled = db.execute(
            "SELECT COUNT(*) FROM seen WHERE owner=? AND rating=?", (owner, rating)
        ).fetchone()[0]
        counts = db.execute(
            "SELECT name,n FROM counts WHERE owner=? AND rating=? ORDER BY n DESC,name LIMIT ?",
            (owner, rating, MAX_LABELS + 1),
        ).fetchall()
        return Baseline(sampled, dict(counts[:MAX_LABELS]), clipped or len(counts) > MAX_LABELS)

    def read(self, owner: int, rating: int, generation: str | None = None) -> Baseline | None:
        if not self.path.is_file():
            return None
        with self.connection() as db:
            if not db.in_transaction:
                db.execute("BEGIN")
            if (
                generation is not None
                and not db.execute(
                    "SELECT 1 FROM samples WHERE owner=? AND rating=? AND generation=?",
                    (owner, rating, generation),
                ).fetchone()
            ):
                return None
            value = self._read(db, owner, rating)
            return value if value.sampled or generation is not None else None

    def record(
        self,
        owner: int,
        rating: int,
        rows: Mapping[int, frozenset[str]],
        generation: str | None = None,
    ) -> Baseline:
        if len(rows) > MAX_BATCH:
            raise SocialError("request-budget")
        with self.connection() as db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            sampled = db.execute(
                "SELECT COUNT(*) FROM seen WHERE owner=? AND rating=?", (owner, rating)
            ).fetchone()[0]
            clipped = False
            for ident, labels in rows.items():
                if len(labels) > 128 or not 0 < ident < 2**53:
                    clipped = True
                    continue
                if sampled >= MAX_SAMPLE:
                    clipped = True
                    break
                if not db.execute(
                    "INSERT OR IGNORE INTO seen VALUES(?,?,?)", (owner, rating, ident)
                ).rowcount:
                    continue
                sampled += 1
                db.executemany(
                    "INSERT INTO counts VALUES(?,?,?,1) "
                    "ON CONFLICT(owner,rating,name) DO UPDATE SET n=n+1",
                    ((owner, rating, label) for label in labels),
                )
            if generation is not None:
                db.execute(
                    "INSERT INTO samples VALUES(?,?,?) ON CONFLICT(owner,rating) "
                    "DO UPDATE SET generation=excluded.generation",
                    (owner, rating, generation),
                )
            return self._read(db, owner, rating, clipped)

    def erase(self, owner: int) -> None:
        if not self.path.exists() and not self.path.is_symlink():
            return
        with self.connection() as db:
            db.execute("DELETE FROM counts WHERE owner=?", (owner,))
            db.execute("DELETE FROM seen WHERE owner=?", (owner,))
            db.execute("DELETE FROM samples WHERE owner=?", (owner,))
