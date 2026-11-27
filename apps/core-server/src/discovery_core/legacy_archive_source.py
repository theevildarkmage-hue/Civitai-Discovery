"""Read-only, metadata-first inventory of the already selected v3 archive."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from .archive import ALL_RATINGS, CHICAGO, CoverageError, Window, unix_milliseconds

IMAGE_COLUMNS = frozenset(
    {"id", "local_date", "username", "created_at", "url", "type", "browsing_level"}
)
DAY_COLUMNS = frozenset({"day", "complete"})
MAX_DAYS = 3 * 36525


class LegacySourceError(ValueError):
    pass


@dataclass(frozen=True)
class LegacyPlan:
    fingerprint: str
    index_version: int
    membership: Literal["reuse", "rebuild"]
    dated_windows: int
    verified_windows: int
    columns: frozenset[str]

    def projection(self) -> dict[str, object]:
        return {
            "indexVersion": self.index_version,
            "membership": self.membership,
            "datedWindows": self.dated_windows,
            "verifiedWindows": self.verified_windows,
        }


def _sidecar(source: Path, name: str) -> Path:
    return source.with_name(source.name + name)


def _plain_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and not path.is_junction()


def _header(path: Path, size: int) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _identity(source: Path, header: bytes | None = None) -> str:
    database_header = _header(source, 100) if header is None else header
    digest = hashlib.sha256(database_header)
    # SQLite's change counter distinguishes transactions even when a coarse
    # filesystem clock and preallocated pages leave stat() values unchanged.
    stamps = []
    for filename in (source, _sidecar(source, "-wal")):
        if _plain_file(filename):
            sample = filename.stat()
            stamps.append((sample.st_dev, sample.st_ino, sample.st_size, sample.st_mtime_ns))
    digest.update(repr(stamps).encode())
    if 2 in database_header[18:20]:
        # WAL commits need not update the main header. The first 96 bytes of
        # the WAL index are two copies of its 48-byte commit header, including
        # its change count, last committed frame checksum and salts. Never
        # sample the following read marks or lock bytes.
        index = _header(_sidecar(source, "-shm"), 96)
        if len(index) != 96 or index[:48] != index[48:] or index[12] != 1:
            raise LegacySourceError("The v3 archive is changing. Prepare another import preview.")
        digest.update(index[:48])
    return digest.hexdigest()


@contextmanager
def open_legacy(source: Path) -> Iterator[tuple[sqlite3.Connection, str]]:
    """Read one consistent SQLite snapshot without initializing the source database."""
    if not _plain_file(source) or _sidecar(source, "-journal").exists():
        raise LegacySourceError("Choose a regular, consistent v3 archive database.")
    header = _header(source, 100)
    if len(header) < 100 or not header.startswith(b"SQLite format 3\0"):
        raise LegacySourceError("The selected file is not a SQLite archive.")
    if 2 in header[18:20] and not all(
        _plain_file(_sidecar(source, name)) for name in ("-wal", "-shm")
    ):
        # Opening an inactive WAL database may create sidecars even as a read-only
        # SQLite reader. Require an existing live WAL family or a finalized export.
        raise LegacySourceError(
            "Use a finalized SQLite export or a live archive with its WAL sidecars."
        )
    signature = _identity(source, header)
    connection = sqlite3.connect(
        source.resolve().as_uri() + "?mode=ro", uri=True, timeout=2, isolation_level=None
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        # Establish the snapshot in this transaction before validating the source signature.
        connection.execute("PRAGMA schema_version").fetchone()
        if _identity(source) != signature:
            raise LegacySourceError("The v3 archive changed as it opened. Try preparing it again.")
        yield connection, signature
    finally:
        connection.close()


def _table_columns(
    db: sqlite3.Connection,
    name: Literal[
        "images",
        "days",
        "block_images",
        "archive_migrations",
        "fixture_archive_images",
        "block_feeds",
        "legacy_block_coverage_audits",
        "seen_creators",
        "sync_state",
        "creator_followers",
        "hidden_creators",
        "hidden_images",
        "hidden_tags",
        "reacted_images",
        "followed_creators",
    ],
) -> frozenset[str]:
    row = db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,)
    ).fetchone()
    if row is None or not str(row[0]).lstrip().upper().startswith("CREATE TABLE"):
        return frozenset()
    return frozenset(
        entry[0]
        for entry in db.execute("SELECT name FROM pragma_table_xinfo(?) WHERE hidden=0", (name,))
    )


def legacy_windows(db: sqlite3.Connection) -> Iterator[tuple[Window, tuple[int, ...], bool]]:
    columns = _table_columns(db, "days")
    fixture_membership = _table_columns(db, "fixture_archive_images")
    any_fixtures = (
        "image_id" in fixture_membership
        and db.execute("SELECT 1 FROM fixture_archive_images LIMIT 1").fetchone() is not None
    )
    can_scope_fixtures = {"block_key", "image_id"}.issubset(_table_columns(db, "block_images"))
    fixture_days: set[str] = set()
    if any_fixtures and can_scope_fixtures:
        fixture_days = {
            row[0]
            for row in db.execute(
                """SELECT DISTINCT substr(b.block_key,1,10)
            FROM fixture_archive_images f JOIN block_images b ON b.image_id=f.image_id LIMIT ?""",
                (MAX_DAYS,),
            )
        }
    cutoff = datetime.now(CHICAGO)
    feeds = {"block_key", "browsing_mask", "complete"}.issubset(_table_columns(db, "block_feeds"))
    audits = {"block_key", "start_utc", "end_utc", "updated_at"}.issubset(
        _table_columns(db, "legacy_block_coverage_audits")
    )
    names = (
        "day",
        "complete",
        "start_utc",
        "end_utc",
        "content_rating",
        "collection_version",
        "updated_at",
    )
    selected = ",".join(name if name in columns else f"NULL AS {name}" for name in names)
    for index, row in enumerate(
        db.execute(f"SELECT {selected} FROM days LIMIT ?", (MAX_DAYS + 1,))  # noqa: S608
    ):
        if index == MAX_DAYS:
            raise LegacySourceError("The v3 archive has too many calendar receipts.")
        key, complete, start, end, level, version, updated = row
        if not isinstance(key, str) or len(key) > 18:
            continue
        label, _, part = key.partition("#")
        try:
            day = date.fromisoformat(label)
            if day.isoformat() != label or not date(2000, 1, 1) <= day <= cutoff.date():
                continue
        except ValueError:
            continue
        windows: tuple[Window, ...]
        if part == "morning":
            windows = (Window.on(day, "morning"),)
        elif part == "evening":
            windows = (Window.on(day, "evening"),)
        elif not part:
            windows = (Window.on(day, "morning"), Window.on(day, "evening"))
        else:
            continue
        levels = (
            ALL_RATINGS
            if level == "X"
            else ALL_RATINGS[:3]
            if level == "Mature"
            else ALL_RATINGS[:2]
        )
        try:
            proven = (
                complete == 1
                and level in ("Soft", "Mature", "X")
                and windows[-1].end_ms <= int(cutoff.timestamp() * 1000)
                and not (any_fixtures and not can_scope_fixtures)
                and label not in fixture_days
                and (unix_milliseconds(start), unix_milliseconds(end))
                == (windows[0].start_ms, windows[-1].end_ms)
            )
        except CoverageError:
            proven = False
        if proven and part:
            # v3.0.2 rechecked every grouped feed for modern half-days and ran
            # a timestamp coverage audit on older halves. A bare receipt is
            # not authority to reopen an unverified half as complete.
            if type(version) is int and version >= 5:
                proven = feeds and all(
                    db.execute(
                        "SELECT 1 FROM block_feeds WHERE block_key=? AND browsing_mask=? AND complete=1",
                        (key, rating),
                    ).fetchone()
                    is not None
                    for rating in levels
                )
            else:
                proven = (
                    audits
                    and db.execute(
                        "SELECT 1 FROM legacy_block_coverage_audits WHERE block_key=? AND start_utc=? AND end_utc=? AND updated_at IS ?",
                        (key, start, end, updated),
                    ).fetchone()
                    is not None
                )
        for window in windows:
            yield window, levels, proven


def inspect_legacy(db: sqlite3.Connection, signature: str) -> LegacyPlan:
    columns = _table_columns(db, "images")
    if not IMAGE_COLUMNS.issubset(columns) or not DAY_COLUMNS.issubset(_table_columns(db, "days")):
        raise LegacySourceError("The SQLite schema does not match a compatible v3 archive.")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    membership = _table_columns(db, "block_images")
    checkpoint = _table_columns(db, "archive_migrations")
    proven_index = version >= 2 or (
        "name" in checkpoint
        and db.execute(
            "SELECT 1 FROM archive_migrations WHERE name='local-date-block-memberships-v1'"
        ).fetchone()
        is not None
    )
    reuse = bool(
        proven_index
        and {"block_key", "image_id"}.issubset(membership)
        and db.execute("SELECT 1 FROM block_images LIMIT 1").fetchone()
    )
    windows: dict[Window, bool] = {}
    for window, _, complete in legacy_windows(db):
        windows[window] = windows.get(window, False) or complete
    return LegacyPlan(
        signature,
        int(version),
        "reuse" if reuse else "rebuild",
        len(windows),
        sum(windows.values()),
        columns,
    )
