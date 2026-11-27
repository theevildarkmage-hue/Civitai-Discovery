from datetime import date
from pathlib import Path

import pytest
from discovery_core.archive import Archive, ArchiveError, Artwork, CollectionRetired, Window
from discovery_core.gallery_build_archive import build_progress, publish_rebuild


def test_rebuild_merges_only_complete_exact_feeds_keeps_old_records_and_restarts_safely(
    tmp_path: Path,
) -> None:
    primary = Archive(tmp_path / "archive.sqlite")
    stage = Archive(tmp_path / "staging.sqlite")
    current_day = date(2026, 2, 1)
    morning, evening = (Window.on(current_day, "morning"), Window.on(current_day, "evening"))
    unrelated = Window.on(date(2026, 2, 2), "morning")

    def page(
        archive: Archive,
        window: Window,
        works: tuple[tuple[int, str], ...],
        stamp: int,
        *,
        finish: bool = True,
    ) -> None:
        feed = archive.due(stamp, ratings=(1,), windows=(window,))
        assert feed is not None
        listings = tuple(
            Artwork(ident, window.start_ms + 100 - offset, creator, rating=1)
            for offset, (ident, creator) in enumerate(works)
        )
        if finish:
            listings += (Artwork(990, window.start_ms - 1, "Outside fixture", rating=1),)
        archive.commit_page(
            feed,
            listings,
            None if finish else "fixture-next",
            observed_at=stamp,
            ordered=True,
            covered=True,
        )

    primary.queue((morning, evening, unrelated), ratings=(1,))
    stage.queue((morning, evening, unrelated), ratings=(1,))
    page(primary, morning, ((31, "Old only"), (32, "Already newer")), 30)
    page(primary, evening, ((33, "Original evening"),), 14)
    page(stage, morning, ((32, "Stale response"), (34, "New morning")), 20)
    page(stage, evening, ((33, "Improved evening"),), 25, finish=False)
    page(stage, unrelated, ((39, "Not selected"),), 25)

    def read(archive: Archive) -> list[tuple[int, str]]:
        with archive.connection() as db:
            return [
                (int(row[0]), str(row[1]))
                for row in db.execute("SELECT id,creator FROM metadata ORDER BY id")
            ]

    before = read(primary)
    status = build_progress(stage, (morning, evening), (1,), 20)
    assert (status.expected, status.complete, status.records, status.pages) == (2, 1, 3, 2)
    with pytest.raises(ArchiveError, match="did not prove complete coverage"):
        publish_rebuild(primary, stage, (morning, evening), (1,))
    assert read(primary) == before

    stage = Archive(stage.path)
    feed = stage.due(26, ratings=(1,), windows=(evening,))
    assert feed is not None and feed.cursor == "fixture-next" and feed.pages == 1
    page(stage, evening, (), 26)
    for _ in range(2):
        publish_rebuild(primary, stage, (morning, evening), (1,))
    assert read(primary) == [
        (31, "Old only"),
        (32, "Already newer"),
        (33, "Improved evening"),
        (34, "New morning"),
    ]
    status = build_progress(primary, (morning, evening), (1,), 30)
    assert (status.expected, status.complete, status.records) == (2, 2, 4)
    pending = primary.due(33, ratings=(1,), windows=(unrelated,))
    assert pending is not None and pending.pages == 0 and pending.status == "queued"


def test_final_authority_check_rolls_back_the_page_and_its_cursor(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    window = Window.on(date(2026, 2, 1), "morning")
    archive.queue((window,), ratings=(1,))
    feed = archive.due(100, ratings=(1,), windows=(window,))
    assert feed is not None
    info = Artwork(17, window.start_ms + 1, "Synthetic", rating=1)
    with pytest.raises(CollectionRetired):
        archive.commit_page(
            feed,
            (info,),
            "retired-cursor",
            observed_at=100,
            ordered=True,
            covered=True,
            still_authorized=lambda: False,
        )
    with archive.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM observed_cursor").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM membership").fetchone()[0] == 0
    assert archive.due(100, ratings=(1,), windows=(window,)) == feed
