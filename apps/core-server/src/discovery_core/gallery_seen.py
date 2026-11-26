"""Local Daily Gallery creator history, scoped to one owner and Chicago date."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

MAX_MARK = 24
APPLICATION_ID = 0x4344534E


class SeenStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            application = db.execute("PRAGMA application_id").fetchone()[0]
            if (version, application) not in ((0, 0), (1, APPLICATION_ID)):
                raise ValueError("Unknown gallery history file.")
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone() is not None:
                    raise ValueError("Unrecognized gallery history file.")
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "CREATE TABLE seen(owner INTEGER NOT NULL, day TEXT NOT NULL, name TEXT NOT NULL, "
                    "PRIMARY KEY(owner,day,name)) STRICT"
                )
                db.execute("PRAGMA application_id = 1128551246")
                db.execute("PRAGMA user_version = 1")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise ValueError("Invalid gallery history file.")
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
            done = db.executemany(
                "INSERT OR IGNORE INTO seen(owner,day,name) VALUES (?,?,?)", values
            ).rowcount
        return max(0, done)
