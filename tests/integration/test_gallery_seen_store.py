import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest
from discovery_core.gallery_seen import APPLICATION_ID, SeenStore
from gallery_fixture import DAY
from social_fixture import OWNER


def test_seen_is_idempotent_persistent_and_owner_and_day_scoped(tmp_path: Path) -> None:
    path = tmp_path / "seen.sqlite"
    first = SeenStore(path)
    assert first.mark(OWNER, DAY, ["One", "ONE", "Two"]) == 2
    assert first.mark(OWNER, DAY, ["one"]) == 0
    assert first.names(OWNER, DAY + timedelta(days=1)) == frozenset()
    assert first.names(OWNER + 1, DAY) == frozenset()
    second = SeenStore(path)
    assert second.names(OWNER, DAY) == frozenset({"one", "two"})
    assert second.names(OWNER, date(2024, 11, 2)) == frozenset()


def test_v1_creator_history_upgrades_without_inventing_artwork_views(tmp_path: Path) -> None:
    path = tmp_path / "seen.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=1")
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute(
            "CREATE TABLE seen(owner INTEGER NOT NULL, day TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(owner,day,name)) STRICT"
        )
        db.execute("INSERT INTO seen VALUES (?,?,?)", (OWNER, DAY.isoformat(), "aster"))
    store = SeenStore(path)
    assert store.creators(OWNER, ["Aster", "Birch"]) == {"aster"}
    assert store.artwork(OWNER, [11, 12]) == set()
    assert store.record(OWNER, [(11, "Aster"), (11, "ASTER"), (12, "Birch")]) == 2
    assert store.record(OWNER, [(11, "Aster")]) == 0
    assert store.names(OWNER, DAY) == {"aster"}
    assert store.creators(OWNER + 1, ["aster"]) == set()
    assert store.artwork(OWNER + 1, [11, 12]) == set()
    reopened = SeenStore(path)
    assert reopened.artwork(OWNER, [11, 12, 13]) == {11, 12}
    assert reopened.creators(OWNER, ["ASTER", "Birch"]) == {"aster", "birch"}


def test_oversized_creator_history_batch_cannot_partially_commit(tmp_path: Path) -> None:
    store = SeenStore(tmp_path / "seen.sqlite")
    previous = ["Previously read"]
    assert store.mark(OWNER, DAY, previous) == 1
    with pytest.raises(ValueError, match="Invalid gallery history update"):
        store.mark(OWNER, DAY, [f"Person {number}" for number in range(25)])
    assert store.names(OWNER, DAY) == frozenset({"previously read"})
    assert store.mark(OWNER, DAY, [f"Person {number}" for number in range(24)]) == 24
