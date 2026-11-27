"""Disk-backed staging for a single owner-bound reaction import."""

import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event

from .archive import LEVELS
from .civitai_gateway import bounded_int, bounded_text
from .profile_import import CHECKPOINT_AGE, ProfileImport
from .social_gateway import (
    PAGE_SIZE,
    POSITIVE_REACTIONS,
    REACTIONS,
    Cursor,
    ReactionPage,
    SocialError,
    SocialGateway,
    reaction_page,
)

# Match the pinned v3 reaction scan ceiling without modifying tag/upload limits.
PROFILE_PAGE_LIMIT = 10_000
PROFILE_WINDOW_PAGES = 128
_BITS = {kind: 1 << index for index, kind in enumerate(REACTIONS)}
_POSITIVE = sum(_BITS[kind] for kind in POSITIVE_REACTIONS)
_GENERATION = re.compile(r"[a-f0-9]{32}")
# Cursors can contain Unicode characters escaped by the JSON encoder.
MAX_CURSOR_BYTES = 12_300


@dataclass(frozen=True)
class ReactionCheckpoint:
    owner: int
    approval: str
    generation: str
    cursor: Cursor | None
    pages: int
    works: int
    stagnant: int
    saved: int

    @property
    def complete(self) -> bool:
        return self.pages > 0 and self.cursor is None


@dataclass(frozen=True)
class PublishedReactions:
    owner: int
    generation: str
    works: int
    creators: int
    completed: int
    reactions: dict[str, int]


class ProfileScan:
    def __init__(self, profile: ProfileImport) -> None:
        self.profile = profile

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self.profile.connect() as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_scan (
                slot INTEGER PRIMARY KEY CHECK (slot=1),
                owner INTEGER NOT NULL, approval TEXT NOT NULL, generation TEXT NOT NULL UNIQUE,
                cursor TEXT NOT NULL, pages INTEGER NOT NULL, works INTEGER NOT NULL,
                stagnant INTEGER NOT NULL, saved INTEGER NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_scan_cursor (
                generation TEXT NOT NULL REFERENCES reaction_scan(generation) ON DELETE CASCADE,
                next TEXT NOT NULL, PRIMARY KEY(generation, next)) WITHOUT ROWID"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_scan_work (
                generation TEXT NOT NULL REFERENCES reaction_scan(generation) ON DELETE CASCADE,
                artwork INTEGER NOT NULL, creator INTEGER NOT NULL, name TEXT, mask INTEGER NOT NULL,
                name_key TEXT, ordinal INTEGER NOT NULL,
                PRIMARY KEY(generation, artwork)) WITHOUT ROWID"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS reaction_scan_creator_order "
                "ON reaction_scan_work(generation,creator,ordinal)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_publication (
                slot INTEGER PRIMARY KEY CHECK (slot=1), owner INTEGER NOT NULL,
                generation TEXT NOT NULL UNIQUE, works INTEGER NOT NULL, creators INTEGER NOT NULL,
                completed INTEGER NOT NULL, reactions TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_creator (
                generation TEXT NOT NULL REFERENCES reaction_publication(generation) ON DELETE CASCADE,
                creator INTEGER NOT NULL, works INTEGER NOT NULL, positive INTEGER NOT NULL, name TEXT,
                PRIMARY KEY(generation, creator)) WITHOUT ROWID"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_positive_alias (
                generation TEXT NOT NULL REFERENCES reaction_publication(generation) ON DELETE CASCADE,
                name_key TEXT NOT NULL, PRIMARY KEY(generation, name_key)) WITHOUT ROWID"""
            )
            yield db

    @staticmethod
    def _current(db: sqlite3.Connection) -> ReactionCheckpoint | None:
        row = db.execute(
            "SELECT owner,approval,generation,CASE WHEN length(cursor) <= ? THEN cursor END,"
            "pages,works,stagnant,saved FROM reaction_scan WHERE slot=1",
            (MAX_CURSOR_BYTES,),
        ).fetchone()
        if row is None:
            return None
        owner, approval, generation, stored, pages, works, stagnant, saved = row
        try:
            cursor = json.loads(stored)
        except TypeError, ValueError, RecursionError:
            raise SocialError("snapshot-shape") from None
        if (
            cursor is not None
            and bounded_int(cursor, zero=True) is None
            and bounded_text(cursor, 1024) is None
            or type(owner) is not int
            or bounded_int(owner) is None
            or not isinstance(approval, str)
            or not 1 <= len(approval) <= 128
            or not isinstance(generation, str)
            or _GENERATION.fullmatch(generation) is None
            or any(type(value) is not int for value in (pages, works, stagnant, saved))
            or not 0 <= pages <= PROFILE_PAGE_LIMIT
            or not 0 <= works <= pages * PAGE_SIZE
            or not 0 <= stagnant < 3
        ):
            raise SocialError("snapshot-shape")
        return ReactionCheckpoint(
            owner, approval, generation, cursor, pages, works, stagnant, saved
        )

    def begin(self, owner: int, approval: str, now: int) -> ReactionCheckpoint:
        if bounded_int(owner) is None or not 1 <= len(approval) <= 128 or now < 0:
            raise SocialError("snapshot-shape")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior = self._current(db)
            except SocialError:
                prior = None
            if (
                prior is not None
                and (prior.owner, prior.approval) == (owner, approval)
                and 0 <= now - prior.saved < CHECKPOINT_AGE
            ):
                return prior
            db.execute("DELETE FROM reaction_scan WHERE slot=1")
            current = ReactionCheckpoint(owner, approval, secrets.token_hex(16), None, 0, 0, 0, now)
            db.execute(
                "INSERT INTO reaction_scan VALUES (1, ?, ?, ?, 'null', 0, 0, 0, ?)",
                (owner, approval, current.generation, now),
            )
            return current

    def append(self, state: ReactionCheckpoint, page: ReactionPage, now: int) -> ReactionCheckpoint:
        rows, cursor = page
        if len(rows) > PAGE_SIZE or state.complete or state.pages >= PROFILE_PAGE_LIMIT:
            raise SocialError("profile-page-cap")
        if not 0 <= now - state.saved < CHECKPOINT_AGE:
            raise SocialError("snapshot-expired")
        generation = state.generation
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            if cursor is not None:
                inserted = db.execute(
                    "INSERT OR IGNORE INTO reaction_scan_cursor VALUES(?,?)",
                    (generation, str(cursor)),
                )
                if inserted.rowcount != 1:
                    raise SocialError("provider-cursor")
            added = 0
            for index, (artwork, creator, name, reactions) in enumerate(rows):
                mask = sum(_BITS[kind] for kind in reactions)
                name_key = name.casefold() if name is not None else None
                prior = db.execute(
                    "SELECT creator FROM reaction_scan_work WHERE generation=? AND artwork=?",
                    (generation, artwork),
                ).fetchone()
                if prior is None:
                    added += 1
                    db.execute(
                        "INSERT INTO reaction_scan_work VALUES (?,?,?,?,?,?,?)",
                        (
                            generation,
                            artwork,
                            creator,
                            name,
                            mask,
                            name_key,
                            state.pages * PAGE_SIZE + index,
                        ),
                    )
                elif prior[0] == creator:
                    db.execute(
                        "UPDATE reaction_scan_work SET name=?,mask=?,name_key=? WHERE generation=? AND artwork=?",
                        (name, mask, name_key, generation, artwork),
                    )
                else:
                    raise SocialError("provider-shape")
            stagnant = state.stagnant + 1 if cursor is not None and added == 0 else 0
            if stagnant >= 3:
                raise SocialError("provider-cursor")
            result = ReactionCheckpoint(
                state.owner,
                state.approval,
                generation,
                cursor,
                state.pages + 1,
                state.works + added,
                stagnant,
                now,
            )
            db.execute(
                "UPDATE reaction_scan SET cursor=?,pages=?,works=?,stagnant=?,saved=? WHERE generation=?",
                (json.dumps(cursor), result.pages, result.works, stagnant, now, generation),
            )
            return result

    def reaction_totals(self, state: ReactionCheckpoint) -> dict[str, int]:
        if not state.complete:
            raise SocialError("snapshot-incomplete")
        with self.connect() as db:
            db.execute("BEGIN")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            return self._totals(db, state.generation)

    @staticmethod
    def _totals(db: sqlite3.Connection, generation: str) -> dict[str, int]:
        counts = db.execute(
            "SELECT sum((mask & ?) != 0), sum((mask & ?) != 0), sum((mask & ?) != 0), "
            "sum((mask & ?) != 0), sum((mask & ?) != 0) "
            "FROM reaction_scan_work WHERE generation=?",
            (*_BITS.values(), generation),
        ).fetchone()
        return {kind: count for kind, count in zip(_BITS, counts, strict=True) if count}

    def fetch_window(
        self,
        gateway: SocialGateway,
        state: ReactionCheckpoint,
        stop: Event,
        allowed: Callable[[], bool],
        clock: Callable[[], int],
        deadline: float,
    ) -> ReactionCheckpoint:
        """Stage live replies from one bounded authorized slice, never publish them."""
        end = min(deadline, time.monotonic() + 180)
        with self.connect() as db:
            if self._current(db) != state:
                raise SocialError("account-unavailable")
        for _ in range(PROFILE_WINDOW_PAGES):
            if state.complete or time.monotonic() >= end:
                return state
            if state.pages >= PROFILE_PAGE_LIMIT:
                raise SocialError("profile-page-cap")
            if not 0 <= clock() - state.saved < CHECKPOINT_AGE:
                raise SocialError("snapshot-expired")
            if stop.is_set() or not allowed():
                raise SocialError("account-unavailable")
            payload: dict[str, object] = {
                "limit": PAGE_SIZE,
                "period": "AllTime",
                "sort": "Newest",
                "reactions": REACTIONS,
                "browsingLevel": sum(LEVELS.values()),
            }
            if state.cursor is not None:
                payload["cursor"] = state.cursor
            raw = gateway.taste_listing(payload, state.owner, stop, end, allowed)
            page = reaction_page(raw, state.owner)
            credential = gateway.credential()
            if stop.is_set() or not allowed() or not credential or credential[0] != state.owner:
                raise SocialError("account-unavailable")
            if time.monotonic() >= end:
                return state
            state = self.append(state, page, clock())
        return state

    def publish(self, state: ReactionCheckpoint, now: int) -> PublishedReactions:
        if not state.complete or not 0 <= now - state.saved < CHECKPOINT_AGE:
            raise SocialError("snapshot-incomplete")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            old = db.execute(
                "SELECT works FROM reaction_publication WHERE owner=?", (state.owner,)
            ).fetchone()
            if old is not None and old[0] >= 25 and state.works * 5 < old[0] * 3:
                raise SocialError("snapshot-shrank")
            works, creators = db.execute(
                "SELECT count(*), count(DISTINCT creator) FROM reaction_scan_work WHERE generation=?",
                (state.generation,),
            ).fetchone()
            if works != state.works:
                raise SocialError("snapshot-shape")
            totals = self._totals(db, state.generation)
            db.execute("DELETE FROM reaction_publication WHERE slot=1")
            db.execute(
                "INSERT INTO reaction_publication VALUES(1,?,?,?,?,?,?)",
                (state.owner, state.generation, works, creators, now, json.dumps(totals)),
            )
            db.execute(
                "INSERT INTO reaction_creator "
                "SELECT w.generation,w.creator,count(*),sum((w.mask & ?) != 0),"
                "(SELECT n.name FROM reaction_scan_work n WHERE n.generation=w.generation "
                "AND n.creator=w.creator AND n.name IS NOT NULL ORDER BY n.ordinal LIMIT 1) "
                "FROM reaction_scan_work w WHERE w.generation=? GROUP BY w.creator",
                (_POSITIVE, state.generation),
            )
            db.execute(
                "INSERT INTO reaction_positive_alias SELECT DISTINCT generation,name_key "
                "FROM reaction_scan_work WHERE generation=? AND name_key IS NOT NULL AND (mask & ?) != 0",
                (state.generation, _POSITIVE),
            )
            db.execute("DELETE FROM reaction_scan WHERE generation=?", (state.generation,))
            return PublishedReactions(state.owner, state.generation, works, creators, now, totals)

    def published(self, owner: int) -> PublishedReactions | None:
        if not self.profile.path.exists() and not self.profile.path.is_symlink():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT owner,generation,works,creators,completed,"
                "CASE WHEN length(reactions) <= 512 THEN reactions END "
                "FROM reaction_publication WHERE owner=?",
                (owner,),
            ).fetchone()
        if row is None:
            return None
        owner_id, generation, works, creators, completed, payload = row
        if (
            bounded_int(owner_id) != owner
            or not isinstance(generation, str)
            or not _GENERATION.fullmatch(generation)
            or any(type(value) is not int for value in (works, creators, completed))
            or not 0 <= creators <= works <= PROFILE_PAGE_LIMIT * PAGE_SIZE
            or completed < 0
        ):
            raise SocialError("snapshot-shape")
        try:
            totals = json.loads(payload)
        except TypeError, ValueError, RecursionError:
            raise SocialError("snapshot-shape") from None
        if not isinstance(totals, dict) or any(
            name not in _BITS or type(count) is not int or not 1 <= count <= works
            for name, count in totals.items()
        ):
            raise SocialError("snapshot-shape")
        return PublishedReactions(owner_id, generation, works, creators, completed, totals)

    def creator_counts(
        self, state: PublishedReactions, creators: tuple[int, ...]
    ) -> dict[int, tuple[int, int]]:
        """Return only requested creator membership, never a full history map."""
        if not 1 <= len(creators) <= 128:
            raise SocialError("request-budget")
        with self.connect() as db:
            items = db.execute(
                "SELECT c.creator,c.works,c.positive FROM reaction_creator c "
                "JOIN reaction_publication p ON p.generation=c.generation "
                "WHERE p.owner=? AND p.generation=? AND c.creator IN (SELECT value FROM json_each(?))",
                (state.owner, state.generation, json.dumps(creators)),
            )
            return {creator: (works, positive) for creator, works, positive in items}

    def creator_names(self, state: PublishedReactions, creators: tuple[int, ...]) -> dict[int, str]:
        if not 1 <= len(creators) <= 128:
            raise SocialError("request-budget")
        with self.connect() as db:
            rows = db.execute(
                "SELECT c.creator,c.name FROM reaction_creator c "
                "JOIN reaction_publication p ON p.generation=c.generation "
                "WHERE p.owner=? AND p.generation=? AND c.name IS NOT NULL "
                "AND c.creator IN (SELECT value FROM json_each(?))",
                (state.owner, state.generation, json.dumps(creators)),
            )
            return dict(rows)

    def positive_aliases(self, state: PublishedReactions, names: tuple[str, ...]) -> frozenset[str]:
        if not 1 <= len(names) <= 128 or any(bounded_text(name, 200) is None for name in names):
            raise SocialError("request-budget")
        keys = tuple(name.casefold() for name in names)
        with self.connect() as db:
            rows = db.execute(
                "SELECT a.name_key FROM reaction_positive_alias a "
                "JOIN reaction_publication p ON p.generation=a.generation "
                "WHERE p.owner=? AND p.generation=? AND a.name_key IN (SELECT value FROM json_each(?))",
                (state.owner, state.generation, json.dumps(keys)),
            )
            return frozenset(name for (name,) in rows)

    def clear(self, owner: int, *, forget: bool = False) -> None:
        if self.profile.path.exists() or self.profile.path.is_symlink():
            with self.connect() as db:
                db.execute("DELETE FROM reaction_scan WHERE owner=?", (owner,))
                if forget:
                    db.execute("DELETE FROM reaction_publication WHERE owner=?", (owner,))
