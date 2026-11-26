from datetime import date, timedelta
from pathlib import Path

from discovery_core.gallery_seen import SeenStore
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
