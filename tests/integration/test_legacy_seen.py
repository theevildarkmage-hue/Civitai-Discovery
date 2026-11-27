import sqlite3
from datetime import date
from itertools import count
from pathlib import Path

import pytest
from discovery_core.gallery_seen import SeenStore
from discovery_core.legacy_archive_source import LegacySourceError
from discovery_core.legacy_seen import import_seen, preview_seen

OWNER = 37
DAY = date(2026, 2, 28)


def legacy(root: Path, *, versioned: bool = True) -> Path:
    source = root / "v3-taste.sqlite3"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE sync_state(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("INSERT INTO sync_state VALUES('account_id',?)", (str(OWNER),))
        db.execute("INSERT INTO sync_state VALUES('legacy-private-note','not an import field')")
        db.execute("CREATE TABLE seen_creators(day TEXT,username_key TEXT,seen_at TEXT)")
        db.executemany(
            "INSERT INTO seen_creators VALUES (?,?,?)",
            [
                (DAY.isoformat(), "Visible Creator", "2026-03-01T03:10:00Z"),
                (DAY.isoformat(), "Old observer", "2026-03-01T03:10:00Z"),
                ("2026-02-31", "Invalid Date", "2026-03-01T03:10:00Z"),
            ],
        )
        if versioned:
            db.execute(
                "ALTER TABLE seen_creators ADD COLUMN tracking_version INTEGER NOT NULL DEFAULT 1"
            )
            db.execute(
                "UPDATE seen_creators SET tracking_version=2 WHERE username_key<>'Old observer'"
            )
    return source


def test_matching_owner_import_preserves_v3_seen_semantics_without_copying_private_data(
    tmp_path: Path,
) -> None:
    source = legacy(tmp_path)
    original = source.read_bytes()
    target = SeenStore(tmp_path / "v4-seen.sqlite3")
    target.mark(OWNER, DAY, ["Already viewed"])
    target.mark(OWNER + 1, DAY, ["Other account record"])
    plan = preview_seen(source, OWNER)
    assert plan.projection() == {"creatorDays": 1, "unreliableRows": 2}
    assert target.names(OWNER, DAY) == {"already viewed"}
    assert import_seen(source, target, OWNER, plan, lambda: True) == 1
    assert import_seen(source, target, OWNER, plan, lambda: True) == 0
    reopened = SeenStore(target.path)
    assert reopened.names(OWNER, DAY) == {"already viewed", "visible creator"}
    assert reopened.names(OWNER + 1, DAY) == {"other account record"}
    assert reopened.artwork(OWNER, [1, 2, 3]) == frozenset()
    assert (
        source.read_bytes() == original and b"not an import field" not in target.path.read_bytes()
    )
    assert not source.with_name(source.name + "-journal").exists()


def test_pre_fix_rows_are_reported_but_not_turned_into_viewing_history(tmp_path: Path) -> None:
    old = legacy(tmp_path, versioned=False)
    target = SeenStore(tmp_path / "views.sqlite3")
    plan = preview_seen(old, OWNER)
    assert plan.projection() == {"creatorDays": 0, "unreliableRows": 3}
    assert import_seen(old, target, OWNER, plan, lambda: True) == 0
    assert not target.names(OWNER, DAY)


def test_wrong_owner_changed_source_and_mid_transaction_revocation_fail_closed(
    tmp_path: Path,
) -> None:
    source = legacy(tmp_path)
    target = SeenStore(tmp_path / "views.sqlite3")
    with pytest.raises(LegacySourceError, match="does not match"):
        preview_seen(source, OWNER + 1)
    previous = preview_seen(source, OWNER)
    with sqlite3.connect(source) as db:
        db.executemany(
            "INSERT INTO seen_creators VALUES (?,?,?,2)",
            [(DAY.isoformat(), f"Creator {index}", "") for index in range(300)],
        )
    with pytest.raises(LegacySourceError, match="changed"):
        import_seen(source, target, OWNER, previous, lambda: True)
    with pytest.raises(LegacySourceError, match="not authorized"):
        import_seen(source, target, OWNER + 1, previous, lambda: True)
    prepared = preview_seen(source, OWNER)
    authorization = count()
    with pytest.raises(ValueError, match="interrupted"):
        import_seen(source, target, OWNER, prepared, lambda: next(authorization) < 2)
    assert not target.names(OWNER, DAY)
    assert import_seen(source, target, OWNER, prepared, lambda: True) == 301
