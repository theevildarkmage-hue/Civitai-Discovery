"""Bounded, owner- and rule-generation-scoped visibility evidence."""

import os
import sqlite3
import stat
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .content_policy import EVIDENCE_TTL, ArtworkTags, ContentShape, ProviderID, SafeLabel

APPLICATION = 0x43444354
CAPACITY = 120_000
PAGE_LIMIT = 32_768
MAX_BYTES = PAGE_LIMIT * 4096
ENTRY_LIMIT = 384 * 1024
TAG_SCHEMA = (
    "CREATE TABLE tags(owner INTEGER NOT NULL, scope TEXT NOT NULL, "
    "id INTEGER NOT NULL, observed INTEGER NOT NULL, payload TEXT NOT NULL, "
    "PRIMARY KEY(owner,scope,id)) STRICT"
)


class TagEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    ids: frozenset[ProviderID] = Field(max_length=512)
    names: frozenset[SafeLabel] = Field(max_length=512)
    observed: int = Field(ge=0)


class ContentTagStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def corrupt(error: Exception) -> bool:
        if isinstance(error, sqlite3.Error):
            return getattr(error, "sqlite_errorcode", 0) & 0xFF in (
                sqlite3.SQLITE_CORRUPT,
                sqlite3.SQLITE_NOTADB,
            )
        return isinstance(error, ContentShape) and str(error) == "invalid-tag-store"

    def prepare(self, *, known_corrupt: bool = False) -> bool:
        candidates = tuple(
            self.path.with_name(self.path.name + suffix)
            for suffix in ("", "-wal", "-shm", "-journal")
        )
        if not known_corrupt and not self.path.exists() and not self.path.is_symlink():
            if not any(path.exists() or path.is_symlink() for path in candidates[1:]):
                return False
            known_corrupt = True
        if not known_corrupt and self.path.is_file() and self.path.stat().st_size == 0:
            known_corrupt = True
        if not known_corrupt:
            try:
                with self._open(write=True) as db:
                    db.execute("SELECT owner,scope,id,observed,payload FROM tags LIMIT 0")
                return False
            except (ContentShape, sqlite3.Error) as error:
                if not self.corrupt(error):
                    raise
        paths = []
        for path in candidates:
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(mode) or path.is_symlink() or path.is_junction():
                raise ContentShape("invalid-tag-store")
            paths.append(path)
        if paths:
            retained = Path(tempfile.mkdtemp(prefix="retained-content-tags-", dir=self.path.parent))
            moved: list[Path] = []
            try:
                for path in paths:
                    os.replace(path, retained / path.name)
                    moved.append(path)
            except OSError:
                for path in reversed(moved):
                    os.replace(retained / path.name, path)
                retained.rmdir()
                raise
        with self._open(write=True):
            pass
        return True

    @contextmanager
    def _open(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        path = self.path
        if path.is_symlink() or path.is_junction():
            raise ContentShape("invalid-tag-store")
        if write and not path.exists():
            with closing(
                os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
            ):
                pass
        if path.stat().st_size > MAX_BYTES:
            raise ContentShape("tag-store-limit")
        suffix = "?mode=rw" if write else "?mode=ro"
        with (
            closing(
                sqlite3.connect(path.absolute().as_uri() + suffix, uri=True, timeout=1.5)
            ) as db,
            db,
        ):
            db.execute("PRAGMA trusted_schema=OFF")
            if write:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
            application = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if write:
                if db.execute("PRAGMA page_size").fetchone()[0] != 4096:
                    raise ContentShape("invalid-tag-store")
                db.execute(f"PRAGMA max_page_count={PAGE_LIMIT}")
                if (application, version) == (0, 0) and db.execute(
                    "SELECT 1 FROM sqlite_master LIMIT 1"
                ).fetchone() is None:
                    db.execute(TAG_SCHEMA)
                    db.execute(f"PRAGMA application_id={APPLICATION}")
                    db.execute("PRAGMA user_version=1")
                    application, version = APPLICATION, 1
            if (application, version) != (APPLICATION, 1):
                raise ContentShape("invalid-tag-store")
            if db.execute(
                "SELECT sql FROM sqlite_schema WHERE name='tags' AND type='table'"
            ).fetchone() != (TAG_SCHEMA,):
                raise ContentShape("invalid-tag-store")
            yield db

    def read(self, owner: int, generation: str, now: int) -> dict[int, ArtworkTags]:
        result: dict[int, ArtworkTags] = {}
        with self._open() as db:
            for ident, observed, payload in db.execute(
                "SELECT id,observed,payload FROM tags WHERE owner=? AND scope=? AND observed>? "
                "AND observed<=? AND length(payload)<=? LIMIT ?",
                (owner, generation, now - EVIDENCE_TTL, now, ENTRY_LIMIT, CAPACITY),
            ):
                try:
                    item = TagEntry.model_validate_json(payload)
                except ValidationError:
                    continue
                if item.observed == observed:
                    result[ident] = ArtworkTags(item.ids, item.names, observed)
        return result

    def write(
        self, owner: int, generation: str, evidence: Mapping[int, ArtworkTags], now: int
    ) -> None:
        with self._open(write=True) as db:
            db.execute(
                "DELETE FROM tags WHERE owner<>? OR scope<>? OR observed<=? OR observed>?",
                (owner, generation, now - EVIDENCE_TTL, now),
            )
            db.executemany(
                "INSERT INTO tags VALUES(?,?,?,?,?) ON CONFLICT(owner,scope,id) DO UPDATE SET "
                "observed=excluded.observed,payload=excluded.payload",
                (
                    (
                        owner,
                        generation,
                        ident,
                        item.observed or 0,
                        TagEntry(
                            ids=item.ids, names=item.names, observed=item.observed or 0
                        ).model_dump_json(),
                    )
                    for ident, item in evidence.items()
                ),
            )
            if db.execute("SELECT count(*) FROM tags").fetchone()[0] > CAPACITY:
                # Do not silently evict current evidence and chase the same window forever.
                raise ContentShape("tag-store-limit")
