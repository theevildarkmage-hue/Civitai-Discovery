from pathlib import Path

import pytest
from archive_integrity_fixture import DAY, corrupt_segment
from discovery_core.archive import Archive, ArchiveError, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.archive_integrity import ArchiveIntegrity, IntegritySelection
from discovery_core.gallery_calendar import gallery_calendar


def test_scope_check_repairs_only_membership_and_retires_wrong_receipt(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    morning, evening = corrupt_segment(archive)
    check = ArchiveIntegrity(archive)
    selection = IntegritySelection(DAY, "morning")
    report = check.check(selection, lambda: True)
    assert (
        ArchiveGallery(archive).popular(GalleryWindow(DAY, "morning"), ["PG"], 0, False)["coverage"]
        == "partial"
    )
    dates = gallery_calendar(archive, DAY.replace(day=1), ["PG"])["days"]
    assert dates == [
        {"day": DAY.isoformat(), "morning": "partial", "evening": "saved", "all": "partial"}
    ]
    assert report["feeds"] == [
        {
            "period": "morning",
            "rating": 1,
            "wrongBounds": True,
            "invalidMemberships": 1,
            "missingMemberships": 1,
        }
    ]
    with archive.connection() as db:
        assert list(
            map(tuple, db.execute("SELECT segment,image_id FROM membership ORDER BY segment"))
        ) == [("evening", 2), ("morning", 2)]
    done = check.repair(selection, lambda: True)
    assert done["repaired"] and done["feeds"] == report["feeds"]
    assert not check.repair(selection, lambda: True)["repaired"]
    with archive.connection() as db:
        assert list(
            map(tuple, db.execute("SELECT segment,image_id FROM membership ORDER BY segment"))
        ) == [("evening", 2), ("morning", 1)]
        receipts = list(
            map(
                tuple,
                db.execute(
                    "SELECT segment,status,start_ms,end_ms,cursor,problem FROM feeds ORDER BY segment"
                ),
            )
        )
        assert receipts == [
            ("evening", "complete", evening.start_ms, evening.end_ms, None, None),
            ("morning", "paused", morning.start_ms, morning.end_ms, None, "coverage-unproven"),
        ]
        assert db.execute("SELECT COUNT(*) FROM observed_cursor").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 2


def test_ownership_change_rolls_back_boundary_and_membership(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    _, evening = corrupt_segment(archive)
    check = ArchiveIntegrity(archive)
    calls = 0

    def retired() -> bool:
        nonlocal calls
        calls += 1
        return calls == 1

    with pytest.raises(ArchiveError, match="session changed"):
        check.repair(IntegritySelection(DAY, "morning"), retired)
    with archive.connection() as db:
        assert tuple(
            db.execute("SELECT status,end_ms FROM feeds WHERE segment='morning'").fetchone()
        ) == (
            "complete",
            evening.end_ms,
        )
        assert (
            db.execute("SELECT image_id FROM membership WHERE segment='morning'").fetchone()[0] == 2
        )
        assert db.execute("SELECT cursor FROM observed_cursor").fetchone()[0] == "retired"


def test_unproven_classification_cannot_complete_or_supply_wrong_membership(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    morning = Window.on(DAY, "morning")
    archive.queue((morning,), ratings=(1, 2))
    first = archive.due(0, ratings=(1,))
    assert first is not None
    scoped = Artwork(1, morning.start_ms + 100, "Fixture", rating=1)
    different = Artwork(2, morning.start_ms + 100, "Fixture", rating=2)
    assert not archive.commit_page(
        first,
        [scoped, different, Artwork(3, morning.start_ms - 1, rating=2)],
        None,
        observed_at=1,
        ordered=True,
        covered=True,
    )
    with archive.connection() as db:
        assert db.execute("SELECT status FROM feeds WHERE rating=1").fetchone()[0] == "paused"
        assert list(map(tuple, db.execute("SELECT rating,image_id FROM membership"))) == [(1, 1)]
    archive.queue((morning,), ratings=(1,), explicit=True)
    first = archive.due(0, ratings=(1,))
    assert first is not None and first.pages == 1
    assert archive.commit_page(
        first,
        [scoped, Artwork(4, morning.start_ms - 1, rating=1)],
        None,
        observed_at=2,
        ordered=True,
        covered=True,
    )
    archive.retry(first, 500, "retired request")
    with archive.connection() as db:
        assert tuple(db.execute("SELECT status,problem FROM feeds WHERE rating=1").fetchone()) == (
            "complete",
            None,
        )
    second = archive.due(0, ratings=(2,))
    assert second is not None
    reclassified = Artwork(1, scoped.created_ms, scoped.creator, rating=2)
    assert archive.commit_page(
        second,
        [reclassified, Artwork(3, morning.start_ms - 1, rating=2)],
        None,
        observed_at=3,
        ordered=True,
        covered=True,
    )
    with archive.connection() as db:
        assert list(map(tuple, db.execute("SELECT rating,image_id FROM membership"))) == [(2, 1)]
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 2
