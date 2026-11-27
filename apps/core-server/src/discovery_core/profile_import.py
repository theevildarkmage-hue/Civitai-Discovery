"""Private, bounded page journal. Only complete imports become social snapshots."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .social_gateway import MAX_PAGES, ReactionPage, SocialError, reaction_page

CHECKPOINT_AGE = 86400
MAX_PAGE_BYTES = 128 * 1024


@dataclass(frozen=True)
class ImportProgress:
    pages: int
    works: int
    follows: int


@dataclass(frozen=True)
class RefreshConsent:
    opted_at: int
    last_attempt: int


class ProfileImport:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink():
            raise SocialError("snapshot-path")
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute(
                """CREATE TABLE IF NOT EXISTS reaction_pages (
                   owner INTEGER NOT NULL, ordinal INTEGER PRIMARY KEY,
                   saved INTEGER NOT NULL, page TEXT NOT NULL,
                   works INTEGER NOT NULL, follows INTEGER NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS refresh_consent (
                   owner INTEGER PRIMARY KEY, approval TEXT NOT NULL,
                   opted_at INTEGER NOT NULL, last_attempt INTEGER NOT NULL)"""
            )
            yield db

    def load(self, owner: int, now: int) -> list[ReactionPage]:
        if not self.path.exists() and not self.path.is_symlink():
            return []
        with self.connect() as db:
            # Only a single authorized run is retained on the installation.
            db.execute("DELETE FROM reaction_pages WHERE owner <> ?", (owner,))
            newest = db.execute("SELECT MAX(saved) FROM reaction_pages").fetchone()[0]
            if newest is None:
                return []
            if type(newest) is not int or not 0 <= now - newest < CHECKPOINT_AGE:
                db.execute("DELETE FROM reaction_pages")
                return []
            rows = db.execute(
                "SELECT ordinal, CASE WHEN length(page) <= ? THEN page ELSE NULL END "
                "FROM reaction_pages ORDER BY ordinal LIMIT ?",
                (MAX_PAGE_BYTES, MAX_PAGES + 1),
            )
            pages: list[ReactionPage] = []
            try:
                for index, (ordinal, payload) in enumerate(rows, 1):
                    if ordinal != index or index > MAX_PAGES or not isinstance(payload, str):
                        raise SocialError("snapshot-shape")
                    if pages and pages[-1][1] is None:
                        raise SocialError("snapshot-shape")
                    pages.append(reaction_page(json.loads(payload), owner))
            except SocialError, ValueError, RecursionError:
                db.execute("DELETE FROM reaction_pages")
                return []
            return pages

    def progress(self, owner: int, now: int) -> ImportProgress | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT ordinal, works, follows FROM reaction_pages "
                "WHERE owner = ? AND saved <= ? AND saved > ? ORDER BY ordinal DESC LIMIT 1",
                (owner, now, now - CHECKPOINT_AGE),
            ).fetchone()
        if row is None:
            return None
        if any(type(value) is not int for value in row):
            return None
        pages, works, follows = row
        if not (1 <= pages <= MAX_PAGES and 0 <= works <= 50_000 and 0 <= follows <= 50_000):
            return None
        return ImportProgress(pages, works, follows)

    def append(self, owner: int, progress: ImportProgress, now: int, page: ReactionPage) -> None:
        rows, cursor = page
        payload = json.dumps(
            {
                "items": [
                    {
                        "id": artwork,
                        "user": {"id": creator, "username": name},
                        "reactions": [{"reaction": reaction} for reaction in sorted(reactions)],
                    }
                    for artwork, creator, name, reactions in rows
                ],
                "nextCursor": cursor,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if len(payload.encode()) > MAX_PAGE_BYTES or not 1 <= progress.pages <= MAX_PAGES:
            raise SocialError("request-budget")
        with self.connect() as db:
            db.execute(
                "INSERT INTO reaction_pages (owner, ordinal, saved, page, works, follows) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (owner, progress.pages, now, payload, progress.works, progress.follows),
            )

    def clear(self, owner: int, *, forget: bool = False) -> None:
        if self.path.exists() or self.path.is_symlink():
            with self.connect() as db:
                db.execute("DELETE FROM reaction_pages WHERE owner = ?", (owner,))
                if forget:
                    db.execute("DELETE FROM refresh_consent WHERE owner = ?", (owner,))

    def consent(self, owner: int, approval: str) -> RefreshConsent | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT opted_at, last_attempt FROM refresh_consent WHERE owner = ? AND approval = ?",
                (owner, approval),
            ).fetchone()
        if row is None or any(type(value) is not int or value < 0 for value in row):
            return None
        return RefreshConsent(*row)

    def set_consent(self, owner: int, approval: str, allowed: bool, now: int) -> None:
        if not allowed and not self.path.exists() and not self.path.is_symlink():
            return
        with self.connect() as db:
            if allowed:
                db.execute(
                    "INSERT INTO refresh_consent VALUES (?, ?, ?, 0) ON CONFLICT(owner) "
                    "DO UPDATE SET approval=excluded.approval, opted_at=excluded.opted_at, "
                    "last_attempt=0 WHERE refresh_consent.approval <> excluded.approval",
                    (owner, approval, now),
                )
                db.execute(
                    "DELETE FROM refresh_consent WHERE owner IN (SELECT owner FROM "
                    "refresh_consent WHERE owner <> ? ORDER BY opted_at DESC, owner LIMIT -1 OFFSET 31)",
                    (owner,),
                )
            else:
                db.execute("DELETE FROM refresh_consent WHERE owner = ?", (owner,))

    def attempted(self, owner: int, approval: str, now: int) -> None:
        if self.path.exists() or self.path.is_symlink():
            with self.connect() as db:
                db.execute(
                    "UPDATE refresh_consent SET last_attempt = ? WHERE owner = ? AND approval = ?",
                    (now, owner, approval),
                )
