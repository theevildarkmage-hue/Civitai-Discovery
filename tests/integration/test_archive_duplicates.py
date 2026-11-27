from datetime import date
from pathlib import Path

from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_duplicates import duplicate_report
from discovery_core.archive_gallery import GalleryWindow
from discovery_core.content_policy import Audience, Switches


def test_duplicate_signal_matches_the_pinned_hash_corpus_and_current_visibility(
    tmp_path: Path,
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    first, second = date(2026, 8, 23), date(2026, 8, 24)
    start = Window.on(first, "morning").start_ms
    tomorrow = Window.on(second, "morning").start_ms
    shared = "UcPPx|WB_N%Mn-oftRWB%Mxbt7WVxuRjWBt7"

    def artwork(
        ident: int,
        stamp: int,
        name: str,
        visual: str | None,
        *,
        rating: int | None = 2,
        width: int = 1024,
    ) -> Artwork:
        return Artwork(
            ident,
            stamp,
            name,
            media_type="image",
            rating=rating,
            availability="available",
            visual_hash=visual,
            width=width,
            height=1209,
        )

    with archive.write() as db:
        db.executemany(
            UPSERT,
            [
                row.columns("fixture", 1)
                for row in (
                    artwork(1, start, "CreatorA", shared),
                    artwork(2, start + 1, "CreatorB", shared),
                    artwork(3, start + 2, "CreatorC", "different-hash"),
                    artwork(4, start + 3, "LegacyNoHash", None),
                    artwork(5, tomorrow, "CreatorA", shared),
                    artwork(6, start + 4, "Restricted", shared, rating=16),
                    artwork(7, start + 5, "Unclassified", shared, rating=None),
                )
            ],
        )
    assert duplicate_report(archive, ["PG-13"], None, GalleryWindow(first, "all")) == {
        "scope": "2026-08-23",
        "imageCount": 4,
        "hashedImages": 3,
        "hashCoveragePercent": 75.0,
        "duplicateGroups": 1,
        "duplicateUploads": 1,
        "crossCreatorGroups": 1,
        "crossDayGroups": 0,
    }
    assert duplicate_report(archive, ["PG-13"], None) == {
        "scope": "all",
        "imageCount": 5,
        "hashedImages": 4,
        "hashCoveragePercent": 80.0,
        "duplicateGroups": 1,
        "duplicateUploads": 2,
        "crossCreatorGroups": 1,
        "crossDayGroups": 1,
    }
    restricted = Audience(None, Switches(), exclusions=frozenset({2}))
    assert duplicate_report(archive, ["PG-13"], restricted, GalleryWindow(first, "morning")) == {
        "scope": "2026-08-23#morning",
        "imageCount": 3,
        "hashedImages": 2,
        "hashCoveragePercent": 66.67,
        "duplicateGroups": 0,
        "duplicateUploads": 0,
        "crossCreatorGroups": 0,
        "crossDayGroups": 0,
    }
    assert duplicate_report(archive, [], restricted)["imageCount"] == 0
    with archive.write() as db:
        db.execute("UPDATE metadata SET width=2048 WHERE id=2")
    assert (
        duplicate_report(archive, ["PG-13"], None, GalleryWindow(first, "morning"))[
            "duplicateGroups"
        ]
        == 0
    )
