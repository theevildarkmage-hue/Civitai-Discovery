import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from discovery_core.legacy_archive_source import LegacySourceError, inspect_legacy, open_legacy
from legacy_source_fixture import seed_legacy_source


def test_half_day_without_complete_reference_feeds_is_not_complete(tmp_path: Path) -> None:
    source = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        seed_legacy_source(db)
        db.executescript("""ALTER TABLE days ADD COLUMN collection_version INTEGER;
        UPDATE days SET day='2024-11-03#morning',end_utc='2024-11-03T18:00:00Z',
            collection_version=5;
        CREATE TABLE block_feeds(block_key TEXT,browsing_mask INTEGER,complete INTEGER,
            PRIMARY KEY(block_key,browsing_mask));
        INSERT INTO block_feeds VALUES('2024-11-03#morning',1,1),('2024-11-03#morning',2,0);""")
        db.commit()
        with open_legacy(source) as (replay, signature):
            incomplete = inspect_legacy(replay, signature)
            assert (incomplete.dated_windows, incomplete.verified_windows) == (1, 0)
        db.execute("UPDATE block_feeds SET complete=1 WHERE browsing_mask=2")
        db.commit()
        with open_legacy(source) as (replay, signature):
            complete = inspect_legacy(replay, signature)
            assert (complete.dated_windows, complete.verified_windows) == (1, 1)


def test_preview_adopts_populated_memberships_without_reading_images_and_detects_missing_table(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        seed_legacy_source(db, version=0)

    def inspect() -> tuple[str, int, str]:
        with open_legacy(path) as (db, signature):
            db.set_authorizer(
                lambda action, table, *_: (
                    sqlite3.SQLITE_DENY
                    if action == sqlite3.SQLITE_READ and table == "images"
                    else sqlite3.SQLITE_OK
                )
            )
            plan = inspect_legacy(db, signature)
            assert "id" in plan.columns and "source" not in plan.projection()
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("DELETE FROM days")
            return plan.membership, plan.verified_windows, signature

    before = path.read_bytes()
    stamp = path.stat()
    state, complete, former = inspect()
    assert (state, complete) == ("reuse", 2)
    assert path.read_bytes() == before
    assert [child.name for child in tmp_path.iterdir()] == [path.name]
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE block_images")
        db.commit()
    assert path.stat().st_size == stamp.st_size
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    state, complete, signature = inspect()
    assert (state, complete) == ("rebuild", 2) and former != signature


def test_source_transaction_remains_consistent_with_a_live_wal_writer(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        seed_legacy_source(writer)
        with open_legacy(path) as (reader, stamp):
            assert inspect_legacy(reader, stamp).membership == "reuse"
            assert reader.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 1
            writer.execute("INSERT INTO images(id) VALUES(8)")
            writer.commit()
            assert reader.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 1
        with open_legacy(path) as (reader, latest):
            assert (
                stamp != latest and reader.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 2
            )
    before = set(tmp_path.iterdir())
    with pytest.raises(LegacySourceError, match="WAL sidecars"):
        with open_legacy(path):
            pytest.fail("A closed WAL archive was opened without sidecars.")
    assert set(tmp_path.iterdir()) == before


def test_wal_reuse_detects_a_commit_without_relying_on_filesystem_clock(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    wal = tmp_path / "legacy.sqlite3-wal"
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        seed_legacy_source(writer)
        writer.execute("PRAGMA wal_checkpoint(RESTART)").fetchone()
        original = {item: item.stat() for item in (path, wal)}
        with open_legacy(path) as (reader, previous):
            assert reader.execute("SELECT width FROM images").fetchone()[0] == 100
        writer.execute("UPDATE images SET width=101")
        writer.commit()
        for item, stamp in original.items():
            assert item.stat().st_size == stamp.st_size
            os.utime(item, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with open_legacy(path) as (reader, latest):
            assert latest != previous
            assert reader.execute("SELECT width FROM images").fetchone()[0] == 101
