import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event

import pytest
from discovery_core.archive import UPSERT, Archive, Artwork
from discovery_core.legacy_archive import (
    MigrationCanceled,
    import_history,
    legacy_preview,
    migrate_legacy,
)
from discovery_core.legacy_archive_source import open_legacy
from discovery_core.snapshots import Snapshots
from legacy_source_fixture import seed_legacy_source


def test_backups_remain_compatible_on_either_side_of_first_import(tmp_path: Path) -> None:
    source = tmp_path / "v3.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        seed_legacy_source(db)
    archive = Archive(tmp_path / "v4" / "archive.sqlite")
    snapshots = Snapshots(archive, tmp_path / "backups")
    original = snapshots.create()
    plan = legacy_preview(source, archive)
    migrate_legacy(source, archive, plan, Event(), lambda: True)
    imported = snapshots.create()
    snapshots.restore(original, original)
    assert archive.overview()["records"] == 0 and import_history(archive, plan.fingerprint) is None
    snapshots.restore(imported, imported)
    assert archive.overview()["records"] == 1 and import_history(archive, plan.fingerprint)


def test_import_publishes_legacy_membership_once_and_repairs_missing_destination_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "v3.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        seed_legacy_source(db)
    original = source.read_bytes()
    archive = Archive(tmp_path / "destination" / "archive.sqlite")
    plan = legacy_preview(source, archive)
    assert plan.membership == "reuse" and plan.verified_windows == 2
    assert archive.overview()["records"] == 0
    counts = migrate_legacy(source, archive, plan, Event(), lambda: True)
    assert (counts.visited, counts.added, counts.existing, counts.feeds, counts.memberships) == (
        1,
        1,
        0,
        4,
        1,
    )
    assert source.read_bytes() == original
    assert not list(archive.path.parent.glob(".legacy-import-*"))
    with archive.connection() as db:
        row = db.execute("SELECT creator,base_model,provenance FROM metadata WHERE id=1").fetchone()
        assert tuple(row) == ("FixtureArtist", "Pony", "legacy-v3-archive")
        assert tuple(
            db.execute("SELECT day,segment,rating,image_id FROM membership").fetchone()
        ) == ("2024-11-03", "morning", 1, 1)

    @contextmanager
    def forbid_source_artwork(path: Path) -> Iterator[tuple[sqlite3.Connection, str]]:
        with open_legacy(path) as (db, stamp):
            db.set_authorizer(
                lambda action, table, *_: (
                    sqlite3.SQLITE_DENY
                    if action == sqlite3.SQLITE_READ and table == "images"
                    else sqlite3.SQLITE_OK
                )
            )
            yield db, stamp

    with monkeypatch.context() as private:
        private.setattr("discovery_core.legacy_archive.open_legacy", forbid_source_artwork)
        duplicate = migrate_legacy(source, archive, plan, Event(), lambda: True)
        assert duplicate.already_imported and duplicate.memberships == 1

    with archive.write() as db:
        db.execute("DELETE FROM membership")
    restored_rows = migrate_legacy(source, archive, plan, Event(), lambda: True)
    assert not restored_rows.already_imported and restored_rows.memberships == 1
    with archive.connection() as db:
        assert db.execute("SELECT image_id FROM membership").fetchall()[0][0] == 1

    with archive.write() as db:
        db.execute("DROP TABLE membership")
        db.execute("UPDATE metadata SET reactions=91 WHERE id=1")
    repaired = migrate_legacy(source, archive, plan, Event(), lambda: True)
    assert (repaired.already_imported, repaired.added, repaired.existing, repaired.memberships) == (
        False,
        0,
        1,
        1,
    )
    with archive.connection() as db:
        assert db.execute("SELECT reactions FROM metadata WHERE id=1").fetchone()[0] == 91
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert source.read_bytes() == original


def test_cancel_or_insert_failure_does_not_publish_a_marker_or_mutate_dates(tmp_path: Path) -> None:
    source = tmp_path / "v3.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        seed_legacy_source(db)
        db.execute("DROP TABLE block_images")
        db.commit()
    original = source.read_bytes()
    archive = Archive(tmp_path / "data" / "archive.sqlite")
    with archive.write() as db:
        db.execute(UPSERT, Artwork(37, 12, "Historical fixture").columns("v4", 12))
    plan = legacy_preview(source, archive)
    assert plan.membership == "rebuild"
    stop = Event()
    with pytest.raises(MigrationCanceled):
        migrate_legacy(source, archive, plan, stop, lambda: True, lambda _: stop.set())
    assert import_history(archive, plan.fingerprint) is None
    with archive.write() as db:
        db.execute("""CREATE TRIGGER fixture_failure BEFORE INSERT ON metadata
            WHEN NEW.id=1 BEGIN SELECT RAISE(ABORT, 'forced test rollback'); END""")
    with pytest.raises(sqlite3.DatabaseError, match="forced test rollback"):
        migrate_legacy(source, archive, plan, Event(), lambda: True)
    assert import_history(archive, plan.fingerprint) is None
    with archive.write() as db:
        assert [row[0] for row in db.execute("SELECT id FROM metadata")] == [37]
        assert db.execute("SELECT COUNT(*) FROM feeds").fetchone()[0] == 0
        db.execute("DROP TRIGGER fixture_failure")
    recovered = migrate_legacy(source, archive, plan, Event(), lambda: True)
    assert recovered.added == 1 and recovered.memberships == 1
    assert source.read_bytes() == original
