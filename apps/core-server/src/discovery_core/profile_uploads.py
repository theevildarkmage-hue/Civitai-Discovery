"""Bounded, owner-scoped history of normalized public uploads for creative insights."""

import json
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .archive import LEVELS, CoverageError, unix_milliseconds
from .civitai_gateway import bounded_int, bounded_text
from .evidence_gate import EvidenceGate
from .profile_evidence import SavedReport
from .provider_tags import tag_names
from .social_gateway import MAX_PAGES, PAGE_SIZE, Cursor, SocialError

MAX_UPLOADS = PAGE_SIZE * MAX_PAGES
MAX_TAGS_PER_UPLOAD = 128
MAX_SIGNAL_TAGS = 25_000
MAX_DB_PAGES = 16_384
MAX_REPORT = 256 * 1024
APPLICATION_ID = 0x43445055


@dataclass(frozen=True)
class Upload:
    ident: int
    created: int | None
    tags: tuple[str, ...] | None
    models: tuple[int, ...]


def normalize_upload(row: dict[str, object], owner: int, ratings: int) -> Upload:
    creator = row.get("user")
    ident = bounded_int(row.get("id"))
    if not isinstance(creator, dict) or bounded_int(creator.get("id")) != owner or ident is None:
        raise SocialError("account-unavailable")
    raw_level = row.get("browsingLevel")
    if raw_level is not None:
        level = bounded_int(raw_level)
        if level is None or level not in LEVELS.values() or not level & ratings:
            raise SocialError("profile-level")
    names = tag_names(row.get("tags"))
    if names is not None and len(names) > MAX_TAGS_PER_UPLOAD:
        names = None
    versions = row.get("modelVersionIds")
    models = (
        tuple(dict.fromkeys(version for raw in versions[:32] if (version := bounded_int(raw))))
        if isinstance(versions, list)
        else ()
    )
    created = None
    for key in ("createdAt", "publishedAt"):
        try:
            created = unix_milliseconds(row.get(key))
            break
        except CoverageError:
            continue
    return Upload(ident, created, tuple(sorted(names)) if names is not None else None, models)


@dataclass(frozen=True)
class Scan:
    owner: int
    ratings: int
    run: int
    pages: int
    cursor: Cursor | None
    covered: bool


@dataclass(frozen=True)
class UploadSummary:
    count: int
    oldest: int | None
    newest: int | None
    without_tags: int
    tags: dict[str, int]
    models: dict[int, int]
    covered: bool
    clipped_tags: bool


@dataclass(frozen=True)
class UploadTally:
    total: int
    tags: dict[str, int]
    models: dict[int, int]
    partial: bool


@dataclass(frozen=True)
class ModelLabel:
    model: int | None
    model_name: str | None
    version_name: str | None


def normalize_label(info: object, version: int) -> ModelLabel | None:
    if not isinstance(info, dict) or bounded_int(info.get("id")) != version:
        return None
    model = info.get("model")
    parent = model if isinstance(model, dict) else {}
    model_id = bounded_int(info.get("modelId")) or bounded_int(parent.get("id"))
    name = bounded_text(parent.get("name"), 160)
    version_name = bounded_text(info.get("name"), 160)
    return ModelLabel(model_id, name, version_name) if name or version_name else None


class ProfileUploads:
    """Path and store operations are private to core. The worker owns live authorization."""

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
            application = db.execute("PRAGMA application_id").fetchone()[0]
            if application != APPLICATION_ID:
                db.execute("BEGIN IMMEDIATE")
                application = db.execute("PRAGMA application_id").fetchone()[0]
                if application not in (0, APPLICATION_ID):
                    raise SocialError("snapshot-shape")
                if application == 0:
                    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                        raise SocialError("snapshot-shape")
                    self._initialize(db)
            yield db

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        commands = (
            "CREATE TABLE scans (owner INTEGER PRIMARY KEY, ratings INTEGER NOT NULL, "
            "run INTEGER NOT NULL, pages INTEGER NOT NULL, cursor TEXT, covered INTEGER NOT NULL) STRICT",
            "CREATE TABLE works (owner INTEGER NOT NULL REFERENCES scans(owner) ON DELETE CASCADE, "
            "id INTEGER NOT NULL, run INTEGER NOT NULL, created INTEGER, "
            "tagged INTEGER NOT NULL, PRIMARY KEY(owner,id)) STRICT",
            "CREATE TABLE tags (owner INTEGER NOT NULL, id INTEGER NOT NULL, name TEXT NOT NULL, "
            "PRIMARY KEY(owner,id,name), FOREIGN KEY(owner,id) REFERENCES works(owner,id) ON DELETE CASCADE) STRICT",
            "CREATE TABLE models (owner INTEGER NOT NULL, id INTEGER NOT NULL, version INTEGER NOT NULL, "
            "PRIMARY KEY(owner,id,version), FOREIGN KEY(owner,id) REFERENCES works(owner,id) ON DELETE CASCADE) STRICT",
            "CREATE TABLE cursors (owner INTEGER NOT NULL REFERENCES scans(owner) ON DELETE CASCADE, "
            "value TEXT NOT NULL, PRIMARY KEY(owner,value)) STRICT",
            "CREATE TABLE model_labels (owner INTEGER NOT NULL REFERENCES scans(owner) ON DELETE CASCADE, "
            "version INTEGER NOT NULL, model INTEGER, model_name TEXT, version_name TEXT, "
            "PRIMARY KEY(owner,version)) STRICT",
            "CREATE TABLE analysis (owner INTEGER PRIMARY KEY REFERENCES scans(owner) ON DELETE CASCADE, "
            "scope TEXT NOT NULL, completed INTEGER NOT NULL, payload TEXT NOT NULL) STRICT",
        )
        for command in commands:
            db.execute(command)
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")

    @staticmethod
    def _read(db: sqlite3.Connection, owner: int) -> Scan | None:
        row = db.execute(
            "SELECT ratings,run,pages,cursor,covered FROM scans WHERE owner=?", (owner,)
        ).fetchone()
        if row is None:
            return None
        mask, run, pages, raw, covered = row
        cursor = json.loads(raw) if raw is not None else None
        if cursor is not None and type(cursor) not in {int, str}:
            raise SocialError("provider-cursor")
        return Scan(owner, mask, run, pages, cursor, bool(covered))

    def begin(self, owner: int, ratings: int) -> Scan:
        with self.connect() as db:
            state = self._read(db, owner)
            if state is None or state.ratings != ratings:
                db.execute("DELETE FROM scans WHERE owner=?", (owner,))
                db.execute("INSERT INTO scans VALUES(?,?,1,0,NULL,0)", (owner, ratings))
                return Scan(owner, ratings, 1, 0, None, False)
            return state

    def append(self, state: Scan, rows: Sequence[Upload], cursor: Cursor | None) -> Scan:
        if len(rows) > PAGE_SIZE or state.pages >= MAX_PAGES:
            raise SocialError("request-budget")
        owner = state.owner
        with self.connect() as db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            if self._read(db, owner) != state:
                raise SocialError("account-unavailable")
            overlap = False
            stored = db.execute("SELECT COUNT(*) FROM works WHERE owner=?", (owner,)).fetchone()[0]
            before = stored
            for row in rows:
                known = db.execute(
                    "SELECT run FROM works WHERE owner=? AND id=?", (owner, row.ident)
                ).fetchone()
                if known:
                    overlap |= known[0] < state.run
                    continue
                if stored >= MAX_UPLOADS:
                    raise SocialError("request-budget")
                db.execute(
                    "INSERT INTO works VALUES(?,?,?,?,?)",
                    (owner, row.ident, state.run, row.created, int(row.tags is not None)),
                )
                db.executemany(
                    "INSERT INTO tags VALUES(?,?,?)",
                    ((owner, row.ident, tag) for tag in (row.tags or ())),
                )
                db.executemany(
                    "INSERT INTO models VALUES(?,?,?)",
                    ((owner, row.ident, version) for version in row.models),
                )
                stored += 1
            if cursor is None or (state.covered and overlap):
                db.execute("DELETE FROM cursors WHERE owner=?", (owner,))
                updated = Scan(owner, state.ratings, state.run + 1, 0, None, True)
            else:
                if (
                    before == stored
                    or db.execute(
                        "SELECT 1 FROM cursors WHERE owner=? AND value=?", (owner, str(cursor))
                    ).fetchone()
                ):
                    raise SocialError("provider-cursor")
                db.execute("INSERT INTO cursors VALUES(?,?)", (owner, str(cursor)))
                updated = Scan(
                    owner, state.ratings, state.run, state.pages + 1, cursor, state.covered
                )
            db.execute(
                "UPDATE scans SET run=?,pages=?,cursor=?,covered=? WHERE owner=?",
                (
                    updated.run,
                    updated.pages,
                    json.dumps(updated.cursor) if updated.cursor is not None else None,
                    int(updated.covered),
                    owner,
                ),
            )
            return updated

    def summary(self, owner: int, ratings: int) -> UploadSummary | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None
        with self.connect() as db:
            state = self._read(db, owner)
            if state is None or state.ratings != ratings:
                return None
            work_count, oldest, newest, known_tags = db.execute(
                "SELECT COUNT(*), MIN(created), MAX(created), COALESCE(SUM(tagged),0) "
                "FROM works WHERE owner=?",
                (owner,),
            ).fetchone()
            ranked_tags = db.execute(
                "SELECT name,COUNT(*) n FROM tags WHERE owner=? "
                "GROUP BY name ORDER BY n DESC,name LIMIT ?",
                (owner, MAX_SIGNAL_TAGS + 1),
            ).fetchall()
            models = dict(
                db.execute(
                    "SELECT version,COUNT(*) n FROM models WHERE owner=? "
                    "GROUP BY version ORDER BY n DESC,version LIMIT 16",
                    (owner,),
                ).fetchall()
            )
            return UploadSummary(
                work_count,
                oldest,
                newest,
                work_count - known_tags,
                dict(ranked_tags[:MAX_SIGNAL_TAGS]),
                models,
                state.covered,
                len(ranked_tags) > MAX_SIGNAL_TAGS,
            )

    def erase(self, owner: int) -> None:
        if self.path.exists() or self.path.is_symlink():
            with self.connect() as db:
                db.execute("DELETE FROM scans WHERE owner=?", (owner,))

    def ranking_tally(
        self, owner: int, ratings: int, *, include_partial: bool = False
    ) -> UploadTally | None:
        if not self.path.is_file():
            return None
        with self.connect() as db:
            deadline = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10_000)
            if not db.in_transaction:
                db.execute("BEGIN")
            state = self._read(db, owner)
            if state is None or state.ratings != ratings:
                return None
            pending = not state.covered or state.cursor is not None
            if pending and not include_partial:
                return None
            total, known = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(tagged),0) FROM works WHERE owner=?", (owner,)
            ).fetchone()
            tags = db.execute(
                "SELECT name, COUNT(*) n FROM tags WHERE owner=? GROUP BY name HAVING n>=3 "
                "ORDER BY n DESC,name LIMIT ?",
                (owner, MAX_SIGNAL_TAGS + 1),
            ).fetchall()
            models = db.execute(
                "SELECT version, COUNT(*) n FROM models WHERE owner=? GROUP BY version "
                "HAVING n*10>=? ORDER BY n DESC,version LIMIT ?",
                (owner, total, MAX_SIGNAL_TAGS + 1),
            ).fetchall()
            return UploadTally(
                total,
                dict(tags[:MAX_SIGNAL_TAGS]),
                dict(models[:MAX_SIGNAL_TAGS]),
                pending
                or known != total
                or len(tags) > MAX_SIGNAL_TAGS
                or len(models) > MAX_SIGNAL_TAGS,
            )

    def labels(self, owner: int, versions: Sequence[int]) -> dict[int, ModelLabel]:
        if not versions:
            return {}
        if len(versions) > 8:
            raise SocialError("request-budget")
        requested = (*versions, *(0,) * (8 - len(versions)))
        with self.connect() as db:
            return {
                version: ModelLabel(model, name, label)
                for version, model, name, label in db.execute(
                    "SELECT version,model,model_name,version_name FROM model_labels "
                    "WHERE owner=? AND version IN (?,?,?,?,?,?,?,?)",
                    (owner, *requested),
                )
            }

    def label(self, owner: int, version: int, label: ModelLabel) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO model_labels VALUES (?,?,?,?,?)",
                (owner, version, label.model, label.model_name, label.version_name),
            )

    def read_report(self, owner: int, scope: str) -> tuple[int, SavedReport] | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT completed,payload FROM analysis WHERE owner=? AND scope=? "
                "AND length(payload) <= ?",
                (owner, scope, MAX_REPORT),
            ).fetchone()
        if row is None:
            return None
        return row[0], SavedReport.model_validate_json(row[1])

    def save_report(self, owner: int, scope: str, completed: int, data: SavedReport) -> None:
        payload = data.model_dump_json()
        if len(payload.encode()) > MAX_REPORT:
            raise SocialError("request-budget")
        with self.connect() as db:
            db.execute(
                "INSERT INTO analysis VALUES(?,?,?,?) ON CONFLICT(owner) DO UPDATE "
                "SET scope=excluded.scope,completed=excluded.completed,payload=excluded.payload",
                (owner, scope, completed, payload),
            )
