"""Core-owned, local viewing history. Dates for Daily creator ranking remain separate."""

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import date
from itertools import batched
from pathlib import Path

MAX_MARK = 24
APPLICATION_ID = 0x4344534E


class SeenStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            application = db.execute("PRAGMA application_id").fetchone()[0]
            if (version, application) not in ((0, 0), (1, APPLICATION_ID), (2, APPLICATION_ID)):
                raise ValueError("Unknown viewing history file.")
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone() is not None:
                    raise ValueError("Unrecognized gallery history file.")
                db.execute(
                    "CREATE TABLE seen(owner INTEGER NOT NULL, day TEXT NOT NULL, name TEXT NOT NULL, "
                    "PRIMARY KEY(owner,day,name)) STRICT"
                )
                db.execute("PRAGMA application_id = 1128551246")
            if version < 2:
                db.execute(
                    "CREATE TABLE viewed_creator(owner INTEGER NOT NULL,name TEXT NOT NULL,PRIMARY KEY(owner,name)) STRICT"
                )
                db.execute(
                    "CREATE TABLE viewed_artwork(owner INTEGER NOT NULL,id INTEGER NOT NULL,PRIMARY KEY(owner,id)) STRICT"
                )
                db.execute("INSERT OR IGNORE INTO viewed_creator SELECT owner,name FROM seen")
                db.execute("PRAGMA user_version = 2")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise ValueError("Invalid viewing history file.")
        with closing(sqlite3.connect(self.path, timeout=1.5)) as db, db:
            yield db

    def names(self, owner: int, day: date) -> frozenset[str]:
        with self._connect() as db:
            return frozenset(
                row[0]
                for row in db.execute(
                    "SELECT name FROM seen WHERE owner=? AND day=?", (owner, day.isoformat())
                )
            )

    def mark(self, owner: int, day: date, names: Sequence[str]) -> int:
        if not 0 < owner <= 2**53 - 1 or len(names) > MAX_MARK:
            raise ValueError("Invalid gallery history update.")
        values = [
            (owner, day.isoformat(), name.casefold())
            for name in dict.fromkeys(names)
            if name and len(name) <= 200 and name.isprintable()
        ]
        if not values:
            return 0
        with self._connect() as db:
            done = self._record(db, owner, (), [value[2] for value in values], day)
        return max(0, done)

    @staticmethod
    def _record(
        db: sqlite3.Connection,
        owner: int,
        ids: Sequence[int],
        names: Sequence[str],
        day: date | None,
    ) -> int:
        db.executemany(
            "INSERT OR IGNORE INTO viewed_creator VALUES (?,?)", ((owner, name) for name in names)
        )
        artwork_count = db.executemany(
            "INSERT OR IGNORE INTO viewed_artwork VALUES (?,?)", ((owner, ident) for ident in ids)
        ).rowcount
        if day is None:
            return artwork_count
        return db.executemany(
            "INSERT OR IGNORE INTO seen VALUES (?,?,?)",
            ((owner, day.isoformat(), name) for name in names),
        ).rowcount

    def record(self, owner: int, works: Sequence[tuple[int, str]], day: date | None = None) -> int:
        if not 0 < owner <= 2**53 - 1 or len(works) > MAX_MARK:
            raise ValueError("Invalid viewing history update.")
        if not works:
            return 0
        valid = [
            (ident, name.casefold())
            for ident, name in works
            if 0 < ident < 2**63 and 0 < len(name) <= 200 and name.isprintable()
        ]
        with self._connect() as db:
            return self._record(
                db,
                owner,
                list({ident for ident, _ in valid}),
                list({name for _, name in valid}),
                day,
            )

    def merge_legacy_creators(
        self,
        owner: int,
        dated_names: Iterable[tuple[date, str]],
        authorized: Callable[[], bool],
    ) -> int:
        """Merge owner-bound legacy encounters, without inventing artwork-level viewing."""
        if not 0 < owner <= 2**53 - 1:
            raise ValueError("Invalid gallery history update.")
        inserted = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for rows in batched(dated_names, 128, strict=False):
                if not authorized():
                    raise ValueError("Reading history import interrupted.")
                names = [
                    (owner, day.isoformat(), name.casefold())
                    for day, name in rows
                    if name and len(name) <= 200 and name.isprintable()
                ]
                db.executemany(
                    "INSERT OR IGNORE INTO viewed_creator VALUES (?,?)",
                    ((ident, name) for ident, _, name in names),
                )
                inserted += db.executemany(
                    "INSERT OR IGNORE INTO seen VALUES (?,?,?)", names
                ).rowcount
            if not authorized():
                raise ValueError("Reading history import interrupted.")
        return inserted

    def artwork(self, owner: int, ids: Sequence[int]) -> frozenset[int]:
        if not ids or len(ids) > MAX_MARK:
            return frozenset()
        with self._connect() as db:
            return frozenset(
                row[0]
                for row in db.execute(
                    "SELECT id FROM viewed_artwork WHERE owner=? AND id IN (SELECT value FROM json_each(?))",
                    (owner, json.dumps(list(ids))),
                )
            )

    def creators(self, owner: int, names: Sequence[str]) -> frozenset[str]:
        if not names or len(names) > MAX_MARK:
            return frozenset()
        with self._connect() as db:
            return frozenset(
                row[0]
                for row in db.execute(
                    "SELECT name FROM viewed_creator WHERE owner=? AND name IN (SELECT value FROM json_each(?))",
                    (owner, json.dumps([name.casefold() for name in names])),
                )
            )
