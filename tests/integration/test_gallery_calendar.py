import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from discovery_core.archive import Archive, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.gallery_calendar import gallery_calendar
from discovery_core.identity import SessionState
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry, ModuleUnavailable
from discovery_core.network import NetworkPolicy
from gallery_fixture import DAY, gallery_fixture


def test_calendar_bounds_receipts_and_never_reads_artwork(tmp_path: Path) -> None:
    class ReceiptsOnly(Archive):
        @contextmanager
        def connection(self) -> Iterator[sqlite3.Connection]:
            with super().connection() as db:
                db.set_authorizer(
                    lambda action, table, *_: (
                        sqlite3.SQLITE_DENY
                        if action == sqlite3.SQLITE_READ and table != "feeds"
                        else sqlite3.SQLITE_OK
                    )
                )
                yield db

    path = tmp_path / "archive.sqlite"
    setup = Archive(path)
    prev_month = date(2026, 10, 31)
    saved = date(2026, 11, 6)
    today = date(2026, 11, 10)
    setup.queue(
        [
            Window.on(day, period)
            for day in (prev_month, saved, today)
            for period in ("morning", "evening")
        ]
    )
    with setup.write() as db:
        db.execute(
            "UPDATE feeds SET status='complete' WHERE day=? OR (rating=1 AND (day=? OR segment='evening'))",
            (saved.isoformat(), today.isoformat()),
        )
    archive = ReceiptsOnly(path)
    data = gallery_calendar(archive, date(2026, 11, 1), ("PG", "PG-13"), today=today)
    assert data == {
        "month": "2026-11",
        "today": "2026-11-10",
        "latest": {"day": "2026-11-06", "segment": "all"},
        "days": [
            {"day": "2026-10-31", "all": "partial", "morning": "partial", "evening": "partial"},
            {"day": "2026-11-06", "all": "saved", "morning": "saved", "evening": "saved"},
        ],
    }
    scoped = gallery_calendar(archive, date(2026, 11, 1), ("PG",), today=today)
    assert scoped["days"] == [
        {"day": "2026-10-31", "all": "partial", "morning": "partial", "evening": "saved"},
        {"day": "2026-11-06", "all": "saved", "morning": "saved", "evening": "saved"},
    ]
    recent = gallery_calendar(archive, date(2026, 10, 1), ("PG",), today=date(2026, 11, 1))
    assert recent["latest"] == {"day": "2026-10-31", "segment": "evening"}
    assert gallery_calendar(archive, date(2026, 10, 1), (), today=today)["days"] == []
    for rejected in (date(1999, 12, 1), today, date(2026, 12, 1)):
        with pytest.raises(ValueError, match="Choose an available calendar month"):
            gallery_calendar(archive, rejected, ("PG",), today=today)
    with pytest.raises(ValueError):
        gallery_calendar(archive, date(2026, 11, 1), ("PG",), today=date(2026, 11, 1))


def test_default_window_selects_a_complete_half_without_changing_explicit_selection(
    tmp_path: Path,
) -> None:
    archive = gallery_fixture(tmp_path)
    newer = date(2024, 11, 4)
    archive.queue([Window.on(newer, "morning"), Window.on(newer, "evening")])
    with archive.write() as db:
        db.execute(
            "UPDATE feeds SET status='complete' WHERE day=? AND segment='evening'",
            (newer.isoformat(),),
        )
    gallery = ArchiveGallery(archive)
    initial = GalleryWindow(None, "all")
    page = gallery.popular(initial, ["PG", "PG-13"], 0, False)
    assert (page["day"], page["segment"], page["coverage"]) == (
        newer.isoformat(),
        "evening",
        "complete",
    )
    assert initial.resolved(page) == GalleryWindow(newer, "evening", ())
    full = gallery.popular(GalleryWindow(newer, "all"), ["PG", "PG-13"], 0, False)
    assert (full["segment"], full["coverage"]) == ("all", "partial")
    assert (
        gallery.popular(GalleryWindow(None, "morning"), ["PG", "PG-13"], 0, False)["day"]
        == DAY.isoformat()
    )


def test_calendar_rechecks_current_owner_and_module_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = gallery_fixture(tmp_path)
    root = tmp_path / "modules/daily-gallery"
    root.mkdir(parents=True)
    (root / "app.json").write_bytes(Path("modules/daily-gallery/app.json").read_bytes())
    services = LocalServices.from_root(tmp_path, NetworkPolicy.loopback(55100))
    registry = ModuleRegistry(
        tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
    )
    registry.active.add("daily-gallery")
    signed_in = SessionState(True, "online", owner_id=100)
    args = ("daily-gallery", DAY.replace(day=1), signed_in)
    assert registry.calendar(*args, fresh=lambda: signed_in)["latest"] == {
        "day": DAY.isoformat(),
        "segment": "all",
    }
    with pytest.raises(ModuleUnavailable):
        registry.calendar(*args, fresh=lambda: SessionState(True, "online", owner_id=101))
    with pytest.raises(ModuleUnavailable):
        registry.calendar(*args, fresh=lambda: SessionState(False))

    def retired(*_: object) -> dict[str, object]:
        registry.active.clear()
        return {"days": []}

    monkeypatch.setattr("discovery_core.modules.gallery_calendar", retired)
    with pytest.raises(ModuleUnavailable):
        registry.calendar(*args, fresh=lambda: signed_in)
