"""Disk-backed staging for a single owner-bound reaction import."""

import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import batched
from threading import Event

from .archive import LEVELS
from .civitai_gateway import bounded_int, bounded_text
from .profile_import import CHECKPOINT_AGE, MAX_PAGE_BYTES, ImportProgress, ProfileImport
from .social_gateway import (
    MAX_PAGES,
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
MAX_FOLLOWS = 50_000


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
    following_count: int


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
                stagnant INTEGER NOT NULL, saved INTEGER NOT NULL, follows INTEGER NOT NULL)"""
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
                completed INTEGER NOT NULL, reactions TEXT NOT NULL,
                follows INTEGER NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_creator (
                generation TEXT NOT NULL REFERENCES reaction_publication(generation) ON DELETE CASCADE,
                creator INTEGER NOT NULL, works INTEGER NOT NULL, positive INTEGER NOT NULL, name TEXT,name_key TEXT,
                PRIMARY KEY(generation, creator)) WITHOUT ROWID"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS reaction_creator_alias ON reaction_creator(generation,name_key)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_positive_alias (
                generation TEXT NOT NULL REFERENCES reaction_publication(generation) ON DELETE CASCADE,
                name_key TEXT NOT NULL, PRIMARY KEY(generation, name_key)) WITHOUT ROWID"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_follow (
                generation TEXT NOT NULL REFERENCES reaction_publication(generation) ON DELETE CASCADE,
                creator INTEGER NOT NULL, PRIMARY KEY(generation, creator)) WITHOUT ROWID"""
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
                "INSERT INTO reaction_scan VALUES (1, ?, ?, ?, 'null', 0, 0, 0, ?, 0)",
                (owner, approval, current.generation, now),
            )
            return current

    def note_follows(self, state: ReactionCheckpoint, following: int) -> None:
        if not 0 <= following <= MAX_FOLLOWS:
            raise SocialError("provider-shape")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            db.execute(
                "UPDATE reaction_scan SET follows=? WHERE generation=?",
                (following, state.generation),
            )

    def progress(self, owner: int, now: int) -> ImportProgress | None:
        if not self.profile.path.exists():
            return None
        with self.connect() as db:
            current = self._current(db)
            if (
                current is None
                or current.owner != owner
                or not 0 <= now - current.saved < CHECKPOINT_AGE
            ):
                return None
            found = db.execute(
                "SELECT follows FROM reaction_scan WHERE generation=?", (current.generation,)
            ).fetchone()
            if found is None or type(found[0]) is not int or not 0 <= found[0] <= MAX_FOLLOWS:
                return None
            return ImportProgress(current.pages, current.works, found[0])

    def append(self, state: ReactionCheckpoint, page: ReactionPage, now: int) -> ReactionCheckpoint:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            return self._append(db, state, page, now)

    def adopt_legacy(self, state: ReactionCheckpoint, now: int) -> ReactionCheckpoint:
        """Move a verified same-owner v4 page journal without extending its lifetime."""
        if state.pages:
            return state
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            newest = db.execute(
                "SELECT max(saved) FROM reaction_pages WHERE owner=?", (state.owner,)
            ).fetchone()[0]
            if newest is None or type(newest) is not int or not 0 <= now - newest < CHECKPOINT_AGE:
                return state
            entries = db.execute(
                "SELECT ordinal,works,CASE WHEN length(page) <= ? THEN page END "
                "FROM reaction_pages WHERE owner=? ORDER BY ordinal LIMIT ?",
                (MAX_PAGE_BYTES, state.owner, MAX_PAGES + 1),
            )
            for ordinal, saved_works, payload in entries:
                if (
                    ordinal != state.pages + 1
                    or ordinal > MAX_PAGES
                    or not isinstance(payload, str)
                ):
                    raise SocialError("snapshot-shape")
                try:
                    page = reaction_page(json.loads(payload), state.owner)
                except ValueError, RecursionError:
                    raise SocialError("snapshot-shape") from None
                state = self._append(db, state, page, now)
                if state.works != saved_works:
                    raise SocialError("snapshot-shape")
            db.execute(
                "UPDATE reaction_scan SET saved=? WHERE generation=?", (newest, state.generation)
            )
            db.execute("DELETE FROM reaction_pages WHERE owner=?", (state.owner,))
            return ReactionCheckpoint(
                state.owner,
                state.approval,
                state.generation,
                state.cursor,
                state.pages,
                state.works,
                state.stagnant,
                newest,
            )

    @staticmethod
    def _append(
        db: sqlite3.Connection, state: ReactionCheckpoint, page: ReactionPage, now: int
    ) -> ReactionCheckpoint:
        rows, cursor = page
        if len(rows) > PAGE_SIZE or state.complete or state.pages >= PROFILE_PAGE_LIMIT:
            raise SocialError("profile-page-cap")
        if not 0 <= now - state.saved < CHECKPOINT_AGE:
            raise SocialError("snapshot-expired")
        generation = state.generation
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

    def publish(
        self,
        state: ReactionCheckpoint,
        now: int,
        followed: frozenset[int],
        *,
        prior_counts: tuple[int, int] = (0, 0),
    ) -> PublishedReactions:
        if not state.complete or not 0 <= now - state.saved < CHECKPOINT_AGE:
            raise SocialError("snapshot-incomplete")
        if len(followed) > MAX_FOLLOWS or any(bounded_int(ident) is None for ident in followed):
            raise SocialError("provider-shape")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._current(db) != state:
                raise SocialError("account-unavailable")
            old = db.execute(
                "SELECT works,follows FROM reaction_publication WHERE owner=?", (state.owner,)
            ).fetchone()
            if any(
                original >= 25 and new * 5 < original * 3
                for original, new in zip(
                    old or prior_counts, (state.works, len(followed)), strict=True
                )
            ):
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
                "INSERT INTO reaction_publication VALUES(1,?,?,?,?,?,?,?)",
                (
                    state.owner,
                    state.generation,
                    works,
                    creators,
                    now,
                    json.dumps(totals),
                    len(followed),
                ),
            )
            db.execute(
                "INSERT INTO reaction_creator "
                "WITH grouped AS MATERIALIZED ("
                "SELECT generation,creator,count(*) AS works,sum((mask & ?) != 0) AS positive,"
                "min(CASE WHEN name IS NOT NULL THEN ordinal END) AS first_name "
                "FROM reaction_scan_work WHERE generation=? GROUP BY creator) "
                "SELECT w.generation,w.creator,w.works,w.positive,n.name,n.name_key "
                "FROM grouped w LEFT JOIN reaction_scan_work n "
                "ON n.generation=w.generation AND n.creator=w.creator AND n.ordinal=w.first_name",
                (_POSITIVE, state.generation),
            )
            db.execute(
                "INSERT INTO reaction_positive_alias SELECT DISTINCT generation,name_key "
                "FROM reaction_scan_work WHERE generation=? AND name_key IS NOT NULL AND (mask & ?) != 0",
                (state.generation, _POSITIVE),
            )
            db.executemany(
                "INSERT INTO reaction_follow VALUES(?,?)",
                ((state.generation, creator) for creator in followed),
            )
            db.execute("DELETE FROM reaction_scan WHERE generation=?", (state.generation,))
            return PublishedReactions(
                state.owner, state.generation, works, creators, now, totals, len(followed)
            )

    def published(self, owner: int) -> PublishedReactions | None:
        if not self.profile.path.exists() and not self.profile.path.is_symlink():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT owner,generation,works,creators,completed,"
                "CASE WHEN length(reactions) <= 512 THEN reactions END,follows "
                "FROM reaction_publication WHERE owner=?",
                (owner,),
            ).fetchone()
        if row is None:
            return None
        owner_id, generation, works, creators, completed, payload, follows = row
        if (
            bounded_int(owner_id) != owner
            or not isinstance(generation, str)
            or not _GENERATION.fullmatch(generation)
            or any(type(value) is not int for value in (works, creators, completed, follows))
            or not 0 <= creators <= works <= PROFILE_PAGE_LIMIT * PAGE_SIZE
            or not 0 <= follows <= MAX_FOLLOWS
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
        return PublishedReactions(owner_id, generation, works, creators, completed, totals, follows)

    def followed(self, state: PublishedReactions) -> frozenset[int]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT f.creator FROM reaction_follow f JOIN reaction_publication p "
                "ON f.generation=p.generation WHERE p.owner=? AND p.generation=? LIMIT ?",
                (state.owner, state.generation, MAX_FOLLOWS + 1),
            )
            creators = frozenset(creator for (creator,) in rows)
        if len(creators) > MAX_FOLLOWS or any(bounded_int(creator) is None for creator in creators):
            raise SocialError("snapshot-shape")
        return creators

    def apply_confirmed_follow(
        self, owner: int, generation: str, creator: int, following: bool
    ) -> bool:
        if bounded_int(creator) is None:
            return False
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT follows FROM reaction_publication WHERE owner=? AND generation=?",
                (owner, generation),
            ).fetchone()
            if row is None:
                return False
            if following:
                exists = db.execute(
                    "SELECT 1 FROM reaction_follow WHERE generation=? AND creator=?",
                    (generation, creator),
                ).fetchone()
                if exists:
                    return True
                if row[0] >= MAX_FOLLOWS:
                    return False
                db.execute("INSERT INTO reaction_follow VALUES(?,?)", (generation, creator))
                change = 1
            else:
                result = db.execute(
                    "DELETE FROM reaction_follow WHERE generation=? AND creator=?",
                    (generation, creator),
                )
                change = -result.rowcount
            db.execute(
                "UPDATE reaction_publication SET follows=follows+? WHERE owner=? AND generation=?",
                (change, owner, generation),
            )
            return True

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

    def display_aliases(self, state: PublishedReactions, names: tuple[str, ...]) -> dict[str, int]:
        if not 1 <= len(names) <= 128 or any(bounded_text(name, 200) is None for name in names):
            raise SocialError("request-budget")
        keys = tuple(name.casefold() for name in names)
        with self.connect() as db:
            rows = db.execute(
                "SELECT c.name_key,min(c.creator) FROM reaction_creator c "
                "JOIN reaction_publication p ON p.generation=c.generation "
                "WHERE p.owner=? AND p.generation=? AND c.name_key IN (SELECT value FROM json_each(?)) "
                "GROUP BY c.name_key HAVING count(*)=1",
                (state.owner, state.generation, json.dumps(keys)),
            )
            return dict(rows)

    def affinities(
        self, state: PublishedReactions, targets: Iterable[tuple[int | None, str]]
    ) -> dict[tuple[int | None, str], int]:
        """Resolve the current archive's candidates in bounded SQL batches."""
        ids: dict[int, int] = {}
        aliases: set[str] = set()
        plan = tuple(dict.fromkeys(targets))
        with self.connect() as db:
            db.execute("BEGIN")
            if (
                db.execute(
                    "SELECT 1 FROM reaction_publication WHERE owner=? AND generation=?",
                    (state.owner, state.generation),
                ).fetchone()
                is None
            ):
                raise SocialError("snapshot-expired")
            for group in batched(
                dict.fromkeys(ident for ident, _ in plan if ident is not None), 128, strict=False
            ):
                rows = db.execute(
                    "SELECT creator,positive FROM reaction_creator WHERE generation=? AND positive>0 "
                    "AND creator IN (SELECT value FROM json_each(?))",
                    (state.generation, json.dumps(group)),
                )
                ids.update(rows)
            for alias_group in batched(
                dict.fromkeys(name for ident, name in plan if ident is None), 128, strict=False
            ):
                rows = db.execute(
                    "SELECT name_key FROM reaction_positive_alias WHERE generation=? "
                    "AND name_key IN (SELECT value FROM json_each(?))",
                    (state.generation, json.dumps(alias_group)),
                )
                aliases.update(name for (name,) in rows)
        return {
            (ident, key): value
            for ident, key in plan
            if (value := ids.get(ident, 0) if ident is not None else int(key in aliases))
        }

    def ordered_creators(
        self, state: PublishedReactions, *, min_positive: int | None = None
    ) -> Generator[tuple[int, str, int, bool]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT c.creator,c.name,CASE WHEN ? IS NULL THEN c.works ELSE c.positive END AS count,"
                "f.creator IS NOT NULL FROM reaction_creator c "
                "JOIN reaction_publication p ON p.generation=c.generation "
                "LEFT JOIN reaction_follow f ON f.generation=c.generation AND f.creator=c.creator "
                "WHERE p.owner=? AND p.generation=? AND c.creator<>p.owner AND c.name IS NOT NULL "
                "AND (? IS NULL OR (c.positive>=? AND f.creator IS NULL)) "
                "ORDER BY count DESC,c.name_key,c.creator",
                (min_positive, state.owner, state.generation, min_positive, min_positive),
            )
            for creator, name, count, following in rows:
                yield creator, name, count, bool(following)

    def clear(self, owner: int, *, forget: bool = False) -> None:
        if self.profile.path.exists() or self.profile.path.is_symlink():
            with self.connect() as db:
                db.execute("DELETE FROM reaction_scan WHERE owner=?", (owner,))
                if forget:
                    db.execute("DELETE FROM reaction_publication WHERE owner=?", (owner,))
