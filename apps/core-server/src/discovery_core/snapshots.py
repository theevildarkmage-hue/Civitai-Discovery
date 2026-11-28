"""User-initiated, validated SQLite snapshots. Credentials are never part of the archive."""

import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import uuid
from collections.abc import Callable
from contextlib import closing
from itertools import islice
from pathlib import Path

from .archive import (
    APP_ID,
    BACKUP_NAME,
    LEGACY_RECEIPT_SCHEMA,
    SCHEMA_VERSION,
    Archive,
    ArchiveError,
)


class RestoreUnavailable(ArchiveError):
    """The selected backup could not finish restoring due to a storage error."""


IMPORT_STAGE = re.compile(r"\.legacy-import-[a-z0-9_]{8}")
SNAPSHOT_STAGE = re.compile(r"snapshot-[a-f0-9]{32}\.tmp(?:-(?:journal|wal|shm))?")
IMPORT_FILES = frozenset(
    {"staging.sqlite", "staging.sqlite-journal", "staging.sqlite-wal", "staging.sqlite-shm"}
)
RECOVERY_STAGE = re.compile(r"archive-recovery-stage-[a-z0-9_]{8}")
RECOVERY_FILES = frozenset(
    name + suffix
    for name in ("schema.sqlite", "restored.sqlite")
    for suffix in ("", "-journal", "-wal", "-shm")
)


def clear_abandoned_archive_staging(root: Path) -> None:
    """Remove only known transient products under the already-held installation lock."""
    if root.is_symlink() or root.is_junction():
        raise ArchiveError("The archive staging location is unavailable.")
    base = root.resolve(strict=True)
    for stage in islice(base.iterdir(), 256):
        files = (
            IMPORT_FILES
            if IMPORT_STAGE.fullmatch(stage.name)
            else RECOVERY_FILES
            if RECOVERY_STAGE.fullmatch(stage.name)
            else frozenset()
        )
        if (
            not files
            or stage.is_symlink()
            or stage.is_junction()
            or not stage.is_dir()
            or stage.resolve().parent != base
        ):
            continue
        members = tuple(islice(stage.iterdir(), len(files) + 1))
        if any(
            item.name not in files
            or not stat.S_ISREG(item.lstat().st_mode)
            or item.is_symlink()
            or item.is_junction()
            or item.resolve().parent != stage
            for item in members
        ):
            continue
        for member in members:
            member.unlink()
        stage.rmdir()
    backups = base / "backups"
    if backups.is_symlink() or backups.is_junction() or not backups.is_dir():
        return
    for snapshot in islice(backups.iterdir(), 256):
        if (
            SNAPSHOT_STAGE.fullmatch(snapshot.name)
            and stat.S_ISREG(snapshot.lstat().st_mode)
            and not snapshot.is_symlink()
            and not snapshot.is_junction()
            and snapshot.resolve().parent == backups
        ):
            snapshot.unlink()


def snapshot_names(root: Path) -> list[str]:
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        return []
    files = [
        path
        for path in islice(root.iterdir(), 5_000)
        if BACKUP_NAME.fullmatch(path.name)
        and path.is_file()
        and not path.is_symlink()
        and not path.is_junction()
    ]
    return [
        path.name for path in sorted(files, key=lambda p: p.stat().st_mtime_ns, reverse=True)[:50]
    ]


class RecoverySnapshots:
    """Restore from an existing local snapshot without opening a damaged archive."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.archive = root / "archive.sqlite"
        self.backups = root / "backups"
        self.lock = threading.Lock()
        self.restored = False

    def status(self) -> dict[str, object]:
        with self.lock:
            return {
                "records": 0,
                "days": [],
                "notices": [],
                "collectionActive": False,
                "backups": [] if self.restored else snapshot_names(self.backups),
                "archiveRecovery": "restored" if self.restored else "required",
            }

    def restore(self, name: str, confirmation: str, allowed: Callable[[], bool]) -> None:
        if not BACKUP_NAME.fullmatch(name) or name != confirmation:
            raise ArchiveError("Explicit confirmation of a saved backup is required.")
        with self.lock:
            if self.restored:
                raise ArchiveError("Restart Discovery before selecting another backup.")
            if not allowed():
                raise ArchiveError("Archive recovery authorization changed.")
            part = self.backups / name
            if (
                not self.backups.is_dir()
                or self.backups.is_symlink()
                or self.backups.is_junction()
                or not part.is_file()
                or part.is_symlink()
                or part.is_junction()
            ):
                raise ArchiveError("Backup not found.")
            try:
                with tempfile.TemporaryDirectory(
                    prefix="archive-recovery-stage-", dir=self.root
                ) as temporary:
                    stage = Path(temporary)
                    clean = Archive(stage / "schema.sqlite")
                    candidate = stage / "restored.sqlite"
                    with (
                        clean.connection() as schema,
                        closing(
                            sqlite3.connect(
                                part.resolve().as_uri() + "?mode=ro&immutable=1",
                                uri=True,
                                timeout=1.5,
                            )
                        ) as source,
                        closing(sqlite3.connect(candidate, timeout=1.5)) as target,
                    ):
                        Snapshots._validate(source, Snapshots._schema(schema))
                        source.backup(target, pages=256)
                        target.execute("PRAGMA journal_mode=DELETE")
                        Snapshots._validate(target, Snapshots._schema(schema))
                    self._retain_and_replace(candidate, allowed)
            except OSError, sqlite3.Error:
                raise RestoreUnavailable("Could not safely replace the damaged archive.") from None
            self.restored = True

    def _retain_and_replace(self, candidate: Path, allowed: Callable[[], bool]) -> None:
        root = self.root.resolve(strict=True)
        source = self.archive
        sides = [source.with_name(source.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
        retained = []
        for path in (source, *sides):
            if path.is_symlink() or path.is_junction():
                raise ArchiveError("The archive recovery location is unsafe.")
            if path.exists():
                if not path.is_file() or path.resolve().parent != root:
                    raise ArchiveError("The archive recovery location is unsafe.")
                retained.append(path)
        if source not in retained:
            raise ArchiveError("The original archive is missing.")
        with candidate.open("r+b") as handle:
            os.fsync(handle.fileno())
        held = Path(tempfile.mkdtemp(prefix="retained-archive-", dir=root))
        for path in retained:
            fd = os.open(held / path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as target, path.open("rb") as original:
                shutil.copyfileobj(original, target, length=256 * 1024)
                target.flush()
                os.fsync(target.fileno())
        if not allowed():
            raise ArchiveError("Archive recovery authorization changed.")
        relocated: list[tuple[Path, Path]] = []
        try:
            for path in retained:
                if path != source:
                    shadow = held / (path.name + ".detached")
                    os.replace(path, shadow)
                    relocated.append((path, shadow))
            os.replace(candidate, source)
        except OSError:
            for path, shadow in reversed(relocated):
                try:
                    os.replace(shadow, path)
                except OSError:
                    # The preserved copy remains available for another recovery attempt.
                    continue
            raise


class Snapshots:
    def __init__(self, archive: Archive, root: Path) -> None:
        self.archive = archive
        self.root = root

    def names(self) -> list[str]:
        return snapshot_names(self.root)

    def create(self) -> str:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = f"snapshot-{uuid.uuid4().hex}.sqlite"
        target = self.root / name
        staging = target.with_suffix(".tmp")
        fd = os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with (
                self.archive.writing,
                self.archive.connection() as current,
                closing(sqlite3.connect(staging, timeout=1.5)) as snapshot,
            ):
                current.backup(snapshot, pages=256)
                snapshot.execute("PRAGMA journal_mode=DELETE")
                self._validate(snapshot, self._schema(current))
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)
        return name

    def restore(self, name: str, confirmation: str) -> None:
        if not BACKUP_NAME.fullmatch(name) or confirmation != name:
            raise ArchiveError("Explicit confirmation of a saved backup is required.")
        source = self.root / name
        if source.is_symlink() or not source.is_file():
            raise ArchiveError("Backup not found.")
        try:
            with (
                self.archive.writing,
                self.archive.connection() as current,
                closing(
                    sqlite3.connect(
                        source.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1.5
                    )
                ) as snapshot,
            ):
                self._validate(snapshot, self._schema(current))
                snapshot.backup(current, pages=256)
        except sqlite3.Error, OSError:
            raise RestoreUnavailable("Backup restore unavailable.") from None

    def remove(self, name: str, confirmation: str) -> None:
        if not BACKUP_NAME.fullmatch(name) or confirmation != name:
            raise ArchiveError("Explicit confirmation of a saved backup is required.")
        target = self.root / name
        with self.archive.writing:
            if target.is_symlink() or not target.is_file():
                raise ArchiveError("Backup not found.")
            target.unlink()

    @staticmethod
    def _schema(db: sqlite3.Connection) -> list[tuple[str, str, str]]:
        return [
            (row[0], row[1], row[2])
            for row in db.execute(
                """SELECT type,name,sql FROM sqlite_schema
                WHERE sql IS NOT NULL ORDER BY type,name"""
            )
            # Accept a manual snapshot from either side of the first import.
            # Only the exact known optional table is compatible, not arbitrary SQL.
            if (row[0], row[1], row[2])
            != ("table", "legacy_archive_receipts", LEGACY_RECEIPT_SCHEMA)
        ]

    @classmethod
    def _validate(cls, db: sqlite3.Connection, expected: list[tuple[str, str, str]]) -> None:
        db.execute("PRAGMA trusted_schema=OFF")
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != APP_ID
            or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
            or cls._schema(db) != expected
            or db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        ):
            raise ArchiveError("Backup format or integrity check failed.")
