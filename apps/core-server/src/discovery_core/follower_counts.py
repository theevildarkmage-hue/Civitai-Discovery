"""Local source of truth for creator follower observations."""

import math
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from .civitai_gateway import bounded_int
from .social_gateway import SocialError

CREATOR_TTL = 86400
RETRY_TTL = 300
MAX_IDS = 96
MAX_SCOPE = 12_100
MAX_RESERVATIONS = 2048
APPLICATION_ID = 0x43444643


@dataclass(frozen=True)
class Observation:
    count: int
    at: float

    def fresh(self, now: float) -> bool:
        return 0 <= now - self.at < CREATOR_TTL


def follower_count(data: object, creator: int) -> int | None:
    if data is None:
        return None
    if not isinstance(data, dict) or bounded_int(data.get("id")) != creator:
        raise SocialError("creator-shape")
    stats = data.get("stats")
    number = stats.get("followerCountAllTime") if isinstance(stats, dict) else None
    if type(number) is float and math.isfinite(number) and number.is_integer():
        number = int(number)
    return bounded_int(number, zero=True)


class FollowerCounts:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        self.lock = Lock()
        self.attempted: OrderedDict[tuple[int, int | str], float] = OrderedDict()
        self.erased_before: OrderedDict[int, float] = OrderedDict()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            application = db.execute("PRAGMA application_id").fetchone()[0]
            if (version, application) not in ((0, 0), (1, APPLICATION_ID)):
                raise ValueError("Unknown creator follower cache.")
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone() is not None:
                    raise ValueError("Unrecognized creator follower cache.")
                db.execute(
                    "CREATE TABLE followers(owner INTEGER NOT NULL,id INTEGER NOT NULL,"
                    "count INTEGER NOT NULL CHECK(count>=0),at REAL NOT NULL,PRIMARY KEY(owner,id)) STRICT"
                )
                db.execute(
                    "CREATE TABLE aliases(owner INTEGER NOT NULL,name TEXT NOT NULL,"
                    "id INTEGER NOT NULL,at REAL NOT NULL,PRIMARY KEY(owner,name)) STRICT"
                )
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                db.execute("PRAGMA user_version = 1")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise ValueError("Invalid creator follower cache.")
        with closing(sqlite3.connect(self.path, timeout=1.5)) as db, db:
            yield db

    def lookup(self, owner: int, ids: Sequence[int]) -> dict[int, Observation]:
        if len(ids) > MAX_IDS:
            raise ValueError("Creator follower lookup exceeds its budget.")
        return self.lookup_many(owner, ids)

    def lookup_many(self, owner: int, ids: Sequence[int]) -> dict[int, Observation]:
        if len(ids) > MAX_SCOPE:
            raise ValueError("Creator follower scope exceeds its budget.")
        if not ids:
            return {}
        result: dict[int, Observation] = {}
        with self._connect() as db:
            for start in range(0, len(ids), MAX_IDS):
                batch = ids[start : start + MAX_IDS]
                holes = ",".join("?" for _ in batch)
                result.update(
                    (ident, Observation(count, at))
                    for ident, count, at in db.execute(
                        f"SELECT id,count,at FROM followers WHERE owner=? AND id IN ({holes})",  # noqa: S608
                        (owner, *batch),
                    )
                )
        return result

    def resolve(self, owner: int, names: Sequence[str]) -> dict[str, int]:
        if len(names) > MAX_IDS:
            raise ValueError("Creator alias lookup exceeds its budget.")
        return self.resolve_many(owner, names)

    def resolve_many(self, owner: int, names: Sequence[str]) -> dict[str, int]:
        if len(names) > MAX_SCOPE:
            raise ValueError("Creator alias scope exceeds its budget.")
        if not names:
            return {}
        result: dict[str, int] = {}
        with self._connect() as db:
            for start in range(0, len(names), MAX_IDS):
                batch = names[start : start + MAX_IDS]
                holes = ",".join("?" for _ in batch)
                result.update(
                    db.execute(
                        f"SELECT name,id FROM aliases WHERE owner=? AND name IN ({holes})",  # noqa: S608
                        (owner, *(name.casefold() for name in batch)),
                    ).fetchall()
                )
        return result

    def reserve(self, owner: int, ids: Sequence[int], limit: int = MAX_IDS) -> tuple[int, ...]:
        """Claim a refresh before sending a batch. Another caller may use cached data."""
        if not 1 <= limit <= MAX_IDS:
            raise ValueError("Creator follower reservation exceeds its budget.")
        with self.lock:
            known = self.lookup(owner, ids)
            now = self.clock()
            reserved = []
            for ident in dict.fromkeys(ids):
                key = (owner, ident)
                if (row := known.get(ident)) is not None and row.fresh(now):
                    continue
                recent = self.attempted.get(key)
                if recent is not None and 0 <= now - recent < RETRY_TTL:
                    continue
                self.attempted[key] = now
                self.attempted.move_to_end(key)
                reserved.append(ident)
                if len(reserved) == limit:
                    break
            while len(self.attempted) > MAX_RESERVATIONS:
                self.attempted.popitem(last=False)
            return tuple(reserved)

    def reserve_names(
        self, owner: int, names: Sequence[str], limit: int = MAX_IDS
    ) -> tuple[str, ...]:
        """An unresolved legacy name must not cause repeated provider lookups."""
        if not 1 <= limit <= MAX_IDS:
            raise ValueError("Creator alias reservation exceeds its budget.")
        with self.lock:
            now = self.clock()
            known = self.resolve(owner, names)
            reserved = []
            for name in dict.fromkeys(names):
                alias = name.casefold()
                if alias in known or not name or len(name) > 200 or not name.isprintable():
                    continue
                key = (owner, alias)
                recent = self.attempted.get(key)
                if recent is not None and 0 <= now - recent < RETRY_TTL:
                    continue
                self.attempted[key] = now
                self.attempted.move_to_end(key)
                reserved.append(name)
                if len(reserved) == limit:
                    break
            while len(self.attempted) > MAX_RESERVATIONS:
                self.attempted.popitem(last=False)
            return tuple(reserved)

    def record(
        self,
        owner: int,
        rows: Sequence[tuple[int, str | None, int | None]],
        observed_at: float,
    ) -> None:
        if not rows:
            return
        if len(rows) > MAX_IDS or not math.isfinite(observed_at):
            raise ValueError("Creator follower write exceeds its budget.")
        with self.lock, self._connect() as db:
            cutoff = self.erased_before.get(owner)
            if cutoff is not None and observed_at <= cutoff:
                return
            db.executemany(
                "INSERT INTO followers VALUES (?,?,?,?) ON CONFLICT(owner,id) DO UPDATE "
                "SET count=excluded.count,at=excluded.at WHERE excluded.at>followers.at",
                (
                    (owner, ident, count, observed_at)
                    for ident, _, count in rows
                    if bounded_int(ident) is not None and bounded_int(count, zero=True) is not None
                ),
            )

            db.executemany(
                "INSERT INTO aliases VALUES (?,?,?,?) ON CONFLICT(owner,name) DO UPDATE "
                "SET id=excluded.id,at=excluded.at WHERE excluded.at>aliases.at",
                (
                    (owner, name.casefold(), ident, observed_at)
                    for ident, name, _ in rows
                    if name
                    and len(name) <= 200
                    and name.isprintable()
                    and bounded_int(ident) is not None
                ),
            )

    def merge_legacy_counts(
        self, owner: int, rows: Sequence[tuple[int, int, float]], authorized: Callable[[], bool]
    ) -> int:
        """Insert display-only observations. Imported names never establish verified aliases."""
        if bounded_int(owner) is None or len(rows) > MAX_SCOPE:
            raise ValueError("Invalid legacy follower scope.")
        cutoff = self.clock() - CREATOR_TTL - 1
        with self.lock, self._connect() as db:
            if not authorized():
                raise ValueError("The legacy follower transfer is no longer authorized.")
            if owner in self.erased_before:
                return 0
            result = db.executemany(
                "INSERT OR IGNORE INTO followers VALUES (?,?,?,?)",
                (
                    (owner, ident, count, min(at, cutoff))
                    for ident, count, at in rows
                    if bounded_int(ident) is not None
                    and bounded_int(count, zero=True) is not None
                    and math.isfinite(at)
                ),
            )
            if not authorized():
                raise ValueError("The legacy follower transfer is no longer authorized.")
            return result.rowcount

    def erase(self, owner: int) -> None:
        with self.lock:
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM aliases WHERE owner=?", (owner,))
                db.execute("DELETE FROM followers WHERE owner=?", (owner,))
            self.erased_before[owner] = self.clock()
            self.erased_before.move_to_end(owner)
            if len(self.erased_before) > MAX_RESERVATIONS:
                self.erased_before.popitem(last=False)
            for key in tuple(self.attempted):
                if key[0] == owner:
                    self.attempted.pop(key)
