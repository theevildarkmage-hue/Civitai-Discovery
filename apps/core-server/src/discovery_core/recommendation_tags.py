"""Durable owner-scoped artwork evidence for ranking, never for visibility policy."""

import json
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock

APPLICATION = 0x43444B54
RECHECK = 24 * 60 * 60
MAX_RESULT = 8 * 1024
CAPACITY = 36_000
MAX_SCOPE = 12_100
MAX_DB_PAGES = 65_536
Tags = frozenset[str]


class RecommendationTags:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.lock = Lock()
        self.retired: dict[int, int] = {}
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            application = db.execute("PRAGMA application_id").fetchone()[0]
            if (version, application) == (2, APPLICATION):
                return
            if (version, application) != (1, APPLICATION):
                if (version, application) != (0, 0) or db.execute(
                    "SELECT 1 FROM sqlite_master LIMIT 1"
                ).fetchone() is not None:
                    raise ValueError("Unknown recommendation tag cache.")
                db.execute(
                    "CREATE TABLE results(owner INTEGER NOT NULL, id INTEGER NOT NULL, "
                    "tags TEXT, checked INTEGER NOT NULL, PRIMARY KEY(owner,id)) STRICT"
                )
                db.execute("CREATE INDEX tag_recommendation_age ON results(checked,owner,id)")
                db.execute(f"PRAGMA application_id={APPLICATION}")
            db.execute(
                "CREATE TABLE resources(owner INTEGER NOT NULL, id INTEGER NOT NULL, "
                "models TEXT NOT NULL, checked INTEGER NOT NULL, PRIMARY KEY(owner,id)) STRICT"
            )
            db.execute("CREATE INDEX resource_recommendation_age ON resources(checked,owner,id)")
            db.execute("PRAGMA user_version=2")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink() or self.path.is_junction():
            raise ValueError("Invalid recommendation tag cache.")
        with closing(sqlite3.connect(self.path, timeout=1.5)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute(f"PRAGMA max_page_count={MAX_DB_PAGES}")
            yield db

    def generation(self, owner: int) -> int:
        with self.lock:
            return self.retired.get(owner, 0)

    def lookup(self, owner: int, artwork: Sequence[int]) -> dict[int, Tags | None]:
        if len(artwork) > MAX_SCOPE:
            raise ValueError("Recommendation tag scope exceeds its budget.")
        result: dict[int, Tags | None] = {}
        now = int(self.clock())
        with self._db() as db:
            for start in range(0, len(artwork), 200):
                batch = artwork[start : start + 200]
                slots = ",".join("?" for _ in batch)
                for ident, stored, checked in db.execute(
                    f"SELECT id,tags,checked FROM results WHERE owner=? AND id IN ({slots})",  # noqa: S608
                    (owner, *batch),
                ):
                    if checked > now:
                        continue
                    if stored is None:
                        if now - checked < RECHECK:
                            result[ident] = None
                        continue
                    if not isinstance(stored, str) or len(stored) > MAX_RESULT:
                        continue
                    try:
                        value = json.loads(stored)
                    except ValueError, RecursionError:
                        continue
                    if (
                        isinstance(value, list)
                        and len(value) <= 512
                        and all(isinstance(item, str) and 0 < len(item) <= 160 for item in value)
                    ):
                        result[ident] = frozenset(value)
        return result

    def record(self, owner: int, generation: int, values: Mapping[int, Tags | None]) -> bool:
        if not 1 <= len(values) <= 12:
            raise ValueError("Invalid recommendation tag batch size.")
        now = int(self.clock())
        rows = []
        for ident, result in values.items():
            outcome = json.dumps(sorted(result), ensure_ascii=False) if result is not None else None
            if outcome is None or len(outcome.encode("utf-8")) <= MAX_RESULT:
                rows.append((owner, ident, outcome, now))
        with self.lock:
            if self.retired.get(owner, 0) != generation:
                return False
            with self._db() as db:
                db.executemany(
                    "INSERT INTO results VALUES(?,?,?,?) ON CONFLICT(owner,id) DO UPDATE SET "
                    "tags=excluded.tags,checked=excluded.checked WHERE "
                    "excluded.checked>=checked AND (excluded.tags IS NOT NULL OR tags IS NULL)",
                    rows,
                )
                size = db.execute("SELECT count(*) FROM results").fetchone()[0]
                if size > CAPACITY:
                    db.execute(
                        "DELETE FROM results WHERE rowid IN (SELECT rowid FROM results "
                        "ORDER BY checked,owner,id LIMIT ?)",
                        (size - CAPACITY,),
                    )
        return True

    def erase(self, owner: int) -> None:
        with self.lock:
            self.retired[owner] = self.retired.get(owner, 0) + 1
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM results WHERE owner=?", (owner,))
                db.execute("DELETE FROM resources WHERE owner=?", (owner,))

    def lookup_models(self, owner: int, artwork: Sequence[int]) -> dict[int, tuple[int, ...]]:
        if len(artwork) > MAX_SCOPE:
            raise ValueError("Recommendation resource scope exceeds its budget.")
        result: dict[int, tuple[int, ...]] = {}
        now = int(self.clock())
        with self._db() as db:
            for start in range(0, len(artwork), 200):
                batch = artwork[start : start + 200]
                slots = ",".join("?" for _ in batch)
                for ident, stored in db.execute(
                    f"SELECT id,models FROM resources WHERE owner=? AND id IN ({slots}) "  # noqa: S608
                    "AND checked>? AND checked<=?",
                    (owner, *batch, now - RECHECK, now),
                ):
                    if len(stored) > 1024:
                        continue
                    try:
                        value = json.loads(stored)
                    except ValueError, RecursionError:
                        continue
                    if (
                        isinstance(value, list)
                        and len(value) <= 32
                        and all(type(item) is int and 0 < item < 2**63 for item in value)
                    ):
                        result[ident] = tuple(value)
        return result

    def record_models(
        self, owner: int, generation: int, values: Mapping[int, tuple[int, ...]]
    ) -> bool:
        if len(values) > 12:
            raise ValueError("Invalid recommendation resource batch size.")
        now = int(self.clock())
        with self.lock:
            if self.retired.get(owner, 0) != generation:
                return False
            if not values:
                return True
            with self._db() as db:
                db.executemany(
                    "INSERT INTO resources VALUES(?,?,?,?) ON CONFLICT(owner,id) DO UPDATE SET "
                    "models=excluded.models,checked=excluded.checked WHERE excluded.checked>=checked",
                    ((owner, ident, json.dumps(models), now) for ident, models in values.items()),
                )
                size = db.execute("SELECT count(*) FROM resources").fetchone()[0]
                if size > CAPACITY:
                    db.execute(
                        "DELETE FROM resources WHERE rowid IN (SELECT rowid FROM resources "
                        "ORDER BY checked,owner,id LIMIT ?)",
                        (size - CAPACITY,),
                    )
            return True
