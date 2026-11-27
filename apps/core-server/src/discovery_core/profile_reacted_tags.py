"""Checkpointed reacted-work membership and normalized tags for private profile analysis."""

import json
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .evidence_gate import EvidenceGate
from .gallery_taste import reaction_strength
from .social_gateway import MAX_PAGES, PAGE_SIZE, REACTIONS, Cursor, SocialError

APPLICATION_ID = 0x43445254
MAX_DB_PAGES = 16_384
MAX_TAGS = 25_000
RECENT_WORKS = 150
STRENGTH = {
    bits: reaction_strength(
        frozenset(name for pos, name in enumerate(REACTIONS) if bits & (1 << pos))
    )
    for bits in range(1 << len(REACTIONS))
}


@dataclass(frozen=True)
class ReactionScan:
    owner: int
    ratings: int
    generation: str
    pages: int
    stagnant: int
    cursor: Cursor | None
    complete: bool


@dataclass(frozen=True)
class Observation:
    artwork: int
    reactions: frozenset[str]
    tags: frozenset[str] | None


@dataclass(frozen=True)
class ReactionEvidence:
    works: int
    tagged: int
    counts: dict[str, int]
    recent_works: int
    recent_reactions: dict[str, int]
    complete: bool
    clipped: bool


@dataclass(frozen=True)
class TasteTally:
    total: float
    weights: dict[str, float]
    support: dict[str, int]
    partial: bool


class ProfileReactionTags:
    def __init__(self, path: Path):
        self.path = path
        self.jobs = EvidenceGate()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise SocialError("snapshot-path")
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(f"PRAGMA max_page_count={MAX_DB_PAGES}")
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                db.execute("BEGIN IMMEDIATE")
                app = db.execute("PRAGMA application_id").fetchone()[0]
                if app not in (0, APPLICATION_ID):
                    raise SocialError("snapshot-shape")
                if app == 0:
                    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                        raise SocialError("snapshot-shape")
                    self._initialize(db)
            yield db

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        statements = (
            "CREATE TABLE scans (owner INTEGER PRIMARY KEY, ratings INTEGER NOT NULL, "
            "generation TEXT NOT NULL, last_complete TEXT, pages INTEGER NOT NULL, "
            "stagnant INTEGER NOT NULL, cursor TEXT) STRICT",
            "CREATE TABLE works (owner INTEGER NOT NULL REFERENCES scans ON DELETE CASCADE, "
            "id INTEGER NOT NULL, known INTEGER NOT NULL, PRIMARY KEY(owner,id)) STRICT",
            "CREATE TABLE labels (owner INTEGER NOT NULL, id INTEGER NOT NULL, name TEXT NOT NULL, "
            "PRIMARY KEY(owner,id,name), FOREIGN KEY(owner,id) REFERENCES works ON DELETE CASCADE) STRICT",
            "CREATE TABLE members (owner INTEGER NOT NULL, generation TEXT NOT NULL, "
            "id INTEGER NOT NULL, ordinal INTEGER NOT NULL, reactions INTEGER NOT NULL, "
            "PRIMARY KEY(owner,generation,id), FOREIGN KEY(owner,id) REFERENCES works ON DELETE CASCADE) STRICT",
            "CREATE INDEX member_order ON members(owner,generation,ordinal,id)",
            "CREATE TABLE cursors (owner INTEGER NOT NULL REFERENCES scans ON DELETE CASCADE, "
            "cursor TEXT NOT NULL, PRIMARY KEY(owner,cursor)) STRICT",
        )
        for statement in statements:
            db.execute(statement)
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")

    @staticmethod
    def _state(db: sqlite3.Connection, owner: int) -> tuple[ReactionScan, str | None] | None:
        row = db.execute(
            "SELECT ratings,generation,last_complete,pages,stagnant,cursor "
            "FROM scans WHERE owner=?",
            (owner,),
        ).fetchone()
        if row is None:
            return None
        ratings, generation, complete, pages, stagnant, raw = row
        cursor = json.loads(raw) if raw is not None else None
        if cursor is not None and type(cursor) not in {int, str}:
            raise SocialError("provider-cursor")
        return ReactionScan(
            owner, ratings, generation, pages, stagnant, cursor, generation == complete
        ), complete

    def begin(self, owner: int, ratings: int, generation: str) -> ReactionScan:
        with self.connect() as db:
            current = self._state(db, owner)
            if current is None or current[0].ratings != ratings:
                db.execute("DELETE FROM scans WHERE owner=?", (owner,))
                db.execute(
                    "INSERT INTO scans VALUES(?,?,?,NULL,0,0,NULL)", (owner, ratings, generation)
                )
            elif current[0].generation == generation:
                return current[0]
            else:
                db.execute(
                    "DELETE FROM members WHERE owner=? AND generation IS NOT ?",
                    (owner, current[1]),
                )
                db.execute(
                    "DELETE FROM works WHERE owner=? AND NOT EXISTS (SELECT 1 FROM members "
                    "WHERE members.owner=works.owner AND members.id=works.id)",
                    (owner,),
                )
                db.execute("DELETE FROM cursors WHERE owner=?", (owner,))
                db.execute(
                    "UPDATE scans SET generation=?,pages=0,stagnant=0,cursor=NULL WHERE owner=?",
                    (generation, owner),
                )
            return ReactionScan(owner, ratings, generation, 0, 0, None, False)

    def incremental(self, scan: ReactionScan) -> bool:
        with self.connect() as db:
            current = self._state(db, scan.owner)
            if current is None or current[0] != scan:
                raise SocialError("account-unavailable")
            return current[1] is not None

    def _facts(self, db: sqlite3.Connection, owner: int, item: Observation) -> None:
        db.execute("INSERT OR IGNORE INTO works VALUES(?,?,0)", (owner, item.artwork))
        if (
            item.tags is not None
            and db.execute(
                "UPDATE works SET known=1 WHERE owner=? AND id=? AND known=0", (owner, item.artwork)
            ).rowcount
        ):
            db.executemany(
                "INSERT INTO labels VALUES(?,?,?)",
                ((owner, item.artwork, tag) for tag in item.tags),
            )

    def append(
        self, scan: ReactionScan, observations: Sequence[Observation], cursor: Cursor | None
    ) -> ReactionScan:
        if len(observations) > PAGE_SIZE or scan.pages >= MAX_PAGES or scan.complete:
            raise SocialError("request-budget")
        owner = scan.owner
        with self.connect() as db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            current = self._state(db, owner)
            if current is None or current[0] != scan:
                raise SocialError("account-unavailable")
            changed = False
            for index, item in enumerate(observations):
                self._facts(db, owner, item)
                bits = sum(
                    1 << position
                    for position, name in enumerate(REACTIONS)
                    if name in item.reactions
                )
                changed |= bool(
                    db.execute(
                        "INSERT OR IGNORE INTO members VALUES(?,?,?,?,?)",
                        (
                            owner,
                            scan.generation,
                            item.artwork,
                            scan.pages * PAGE_SIZE + index,
                            bits,
                        ),
                    ).rowcount
                )
                db.execute(
                    "UPDATE members SET reactions=reactions | ? WHERE owner=? AND generation=? AND id=?",
                    (bits, owner, scan.generation, item.artwork),
                )
            if cursor is None:
                if current[1] is not None:
                    before = self._count(db, owner, current[1])
                    after = self._count(db, owner, scan.generation)
                    if before >= 25 and after * 5 < before * 3:
                        raise SocialError("snapshot-shrank")
                db.execute(
                    "DELETE FROM members WHERE owner=? AND generation <> ?",
                    (owner, scan.generation),
                )
                db.execute(
                    "DELETE FROM works WHERE owner=? AND NOT EXISTS (SELECT 1 FROM members "
                    "WHERE members.owner=works.owner AND members.generation=? AND members.id=works.id)",
                    (owner, scan.generation),
                )
                db.execute("DELETE FROM cursors WHERE owner=?", (owner,))
                db.execute(
                    "UPDATE scans SET last_complete=generation,cursor=NULL,stagnant=0,pages=? WHERE owner=?",
                    (scan.pages + 1, owner),
                )
                return ReactionScan(
                    owner, scan.ratings, scan.generation, scan.pages + 1, 0, None, True
                )
            stagnant = 0 if changed else scan.stagnant + 1
            if (
                stagnant >= 3
                or not db.execute(
                    "INSERT OR IGNORE INTO cursors VALUES(?,?)", (owner, str(cursor))
                ).rowcount
            ):
                raise SocialError("provider-cursor")
            db.execute(
                "UPDATE scans SET pages=?,stagnant=?,cursor=? WHERE owner=?",
                (scan.pages + 1, stagnant, json.dumps(cursor), owner),
            )
            return ReactionScan(
                owner, scan.ratings, scan.generation, scan.pages + 1, stagnant, cursor, False
            )

    @staticmethod
    def _count(db: sqlite3.Connection, owner: int, generation: str) -> int:
        return int(
            db.execute(
                "SELECT COUNT(*) FROM members WHERE owner=? AND generation=?", (owner, generation)
            ).fetchone()[0]
        )

    def missing(self, scan: ReactionScan, limit: int) -> tuple[int, ...]:
        if not 1 <= limit <= PAGE_SIZE:
            raise SocialError("request-budget")
        with self.connect() as db:
            current = self._state(db, scan.owner)
            if current is None or current[0] != scan:
                raise SocialError("account-unavailable")
            return tuple(
                int(artwork)
                for (artwork,) in db.execute(
                    "SELECT members.id FROM members JOIN works USING(owner,id) "
                    "WHERE members.owner=? AND members.generation=? AND works.known=0 "
                    "ORDER BY members.ordinal LIMIT ?",
                    (scan.owner, scan.generation, limit),
                )
            )

    def fill(self, scan: ReactionScan, items: Sequence[Observation]) -> None:
        with self.connect() as db:
            current = self._state(db, scan.owner)
            if current is None or current[0] != scan:
                raise SocialError("account-unavailable")
            for item in items:
                if db.execute(
                    "SELECT 1 FROM members WHERE owner=? AND generation=? AND id=?",
                    (scan.owner, scan.generation, item.artwork),
                ).fetchone():
                    self._facts(db, scan.owner, item)

    def summary(self, scan: ReactionScan) -> ReactionEvidence:
        with self.connect() as db:
            current = self._state(db, scan.owner)
            if current is None or current[0] != scan:
                raise SocialError("account-unavailable")
            parameters = (scan.owner, scan.generation)
            works, tagged = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(works.known),0) FROM members JOIN works USING(owner,id) "
                "WHERE members.owner=? AND members.generation=?",
                parameters,
            ).fetchone()
            raw = db.execute(
                "SELECT labels.name, COUNT(*) n FROM members JOIN labels USING(owner,id) "
                "WHERE members.owner=? AND members.generation=? GROUP BY labels.name "
                "ORDER BY n DESC,labels.name LIMIT ?",
                (*parameters, MAX_TAGS + 1),
            ).fetchall()
            recent = db.execute(
                "SELECT reactions FROM members WHERE owner=? AND generation=? ORDER BY ordinal,id LIMIT ?",
                (*parameters, RECENT_WORKS),
            ).fetchall()
        reactions = Counter(
            name
            for (bits,) in recent
            for position, name in enumerate(REACTIONS)
            if bits & (1 << position)
        )
        return ReactionEvidence(
            works,
            tagged,
            dict(raw[:MAX_TAGS]),
            len(recent),
            dict(reactions),
            scan.complete,
            len(raw) > MAX_TAGS,
        )

    def ranking_tally(
        self, owner: int, ratings: int, generation: str, *, include_partial: bool = False
    ) -> TasteTally | None:
        """Read a current matching activity scan, without exporting work identifiers."""
        if not self.path.is_file():
            return None
        with self.connect() as db:
            deadline = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10_000)
            if not db.in_transaction:
                db.execute("BEGIN")
            state = self._state(db, owner)
            if (
                state is None
                or (not state[0].complete and not include_partial)
                or (state[0].ratings, state[0].generation) != (ratings, generation)
            ):
                return None
            db.create_function(
                "ranking_strength", 1, lambda bits: STRENGTH.get(bits, 0.0), deterministic=True
            )
            total, missing = db.execute(
                "SELECT COALESCE(SUM(ranking_strength(reactions)),0.0), "
                "COUNT(*) FILTER (WHERE known=0 AND ranking_strength(reactions)>0) "
                "FROM members JOIN works USING(owner,id) WHERE members.owner=? AND generation=?",
                (owner, generation),
            ).fetchone()
            rows = db.execute(
                "SELECT name, SUM(ranking_strength(reactions)) weighted, COUNT(*) support "
                "FROM members JOIN labels USING(owner,id) WHERE members.owner=? AND generation=? "
                "AND ranking_strength(reactions)>0 GROUP BY name HAVING support>=3 "
                "ORDER BY weighted DESC,name LIMIT ?",
                (owner, generation, MAX_TAGS + 1),
            ).fetchall()
        return TasteTally(
            float(total),
            {name: float(weight) for name, weight, _ in rows[:MAX_TAGS]},
            {name: int(n) for name, _, n in rows[:MAX_TAGS]},
            not state[0].complete or missing > 0 or len(rows) > MAX_TAGS,
        )

    def erase(self, owner: int) -> None:
        if self.path.exists() or self.path.is_symlink():
            with self.connect() as db:
                db.execute("DELETE FROM scans WHERE owner=?", (owner,))
