import threading
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from discovery_core.archive import Archive, Artwork
from discovery_core.civitai_gateway import Page
from discovery_core.gallery_build import BuildBusy, BuildScope, GalleryBuilder
from discovery_core.gallery_build_plan import BuildCommand, BuildSelection

NOW = datetime(2026, 2, 4, tzinfo=UTC)
SELECTION = BuildSelection(day=date(2026, 2, 1), segment="morning", coverage="safe")
APPROVAL = "f" * 64


def test_builder_keeps_the_exact_checkpoint_during_stop_owner_change_and_restart(
    tmp_path: Path,
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    (window,) = SELECTION.windows(NOW)
    scope = BuildScope(owner=17, app="daily-gallery", approval=APPROVAL, selection=SELECTION)
    alternate = scope.model_copy(update={"owner": 18})
    active_owner = 17
    held, release = threading.Event(), threading.Event()
    requests: list[tuple[int, str | None]] = []

    def fetch(rating: int, cursor: str | None, cancel: threading.Event) -> Page:
        requests.append((rating, cursor))
        if len(requests) == 2:
            assert (rating, cursor) == (1, "resume-here")
            held.set()
            assert release.wait(5)
            assert cancel.is_set()
            return Page(
                (
                    Artwork(71, window.start_ms + 4, "Late", rating=rating),
                    Artwork(72, window.start_ms - 1, rating=rating),
                ),
                None,
            )
        if len(requests) == 1:
            return Page((Artwork(31, window.start_ms + 8, "Saved", rating=rating),), "resume-here")
        return Page(
            (
                Artwork(90 + rating, window.start_ms + 1, "Finished", rating=rating),
                Artwork(91, window.start_ms - 1, rating=rating),
            ),
            None,
        )

    reservation = threading.Lock()

    def start_service() -> GalleryBuilder:
        return GalleryBuilder(
            tmp_path,
            archive,
            fetch,
            reservation,
            lambda candidate: candidate.owner == active_owner and candidate.approval == APPROVAL,
            clock=lambda: NOW,
        )

    builder = start_service()
    assert builder.status(scope)["phase"] == "ready"
    assert builder.command(scope, BuildCommand(action="start"))["phase"] == "working"
    assert builder.tick() == 1
    assert builder.status(scope)["records"] == 1
    worker = threading.Thread(target=builder.tick)
    worker.start()
    assert held.wait(3)
    active_owner = 18
    try:
        assert builder.command(alternate, BuildCommand(action="stop"))["workingElsewhere"] is True
        with pytest.raises(BuildBusy, match="cannot collect"):
            builder.command(scope, BuildCommand(action="stop"))
        active_owner = 17
        assert builder.command(scope, BuildCommand(action="stop"))["phase"] == "paused"
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert builder.status(scope)["records"] == 1

    builder = start_service()
    assert builder.tick() == 0
    assert builder.status(scope)["phase"] == "paused"
    assert builder.command(scope, BuildCommand(action="continue"))["phase"] == "working"
    assert builder.tick() == 1
    assert builder.tick() == 1
    result = builder.status(scope)
    assert result["phase"] == "complete" and result["records"] == 3 and result["available"] is True
    assert requests == [(1, None), (1, "resume-here"), (1, "resume-here"), (2, None)]
    with archive.connection() as db:
        assert db.execute("SELECT 1 FROM metadata WHERE id=71").fetchone() is None


def test_rebuild_keeps_complete_coverage_and_requires_exact_confirmation(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    windows = SELECTION.windows(NOW)
    scope = BuildScope(owner=17, app="daily-gallery", approval=APPROVAL, selection=SELECTION)
    (window,) = windows
    request_count = 0

    def fetch(rating: int, cursor: str | None, cancel: threading.Event) -> Page:
        nonlocal request_count
        assert cursor is None and not cancel.is_set()
        request_count += 1
        return Page(
            (
                Artwork(50 + rating, window.start_ms + 8, "Staged", rating=rating),
                Artwork(75, window.start_ms - 1, rating=rating),
            ),
            None,
        )

    archive.queue(windows, ratings=SELECTION.ratings)
    for rating in SELECTION.ratings:
        feed = archive.due(10, ratings=(rating,), windows=windows)
        assert feed is not None
        archive.commit_page(
            feed,
            (
                Artwork(10 + rating, window.start_ms + 8, "Already saved", rating=rating),
                Artwork(75, window.start_ms - 1, rating=rating),
            ),
            None,
            observed_at=10,
            ordered=True,
            covered=True,
        )
    gallery = GalleryBuilder(
        tmp_path,
        archive,
        fetch,
        threading.Lock(),
        lambda wanted: wanted == scope,
        clock=lambda: NOW,
    )
    with pytest.raises(BuildBusy, match="Confirm the archive date"):
        gallery.command(scope, BuildCommand(action="rebuild", confirmation=date(2026, 2, 2)))
    assert request_count == 0
    result = gallery.command(scope, BuildCommand(action="rebuild", confirmation=SELECTION.day))
    assert result["available"] is True and result["rebuilding"] is True and result["records"] == 0
    assert gallery.tick() == 1
    with archive.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 2
    assert gallery.tick() == 1
    assert gallery.status(scope)["phase"] == "complete"
    with archive.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 4
