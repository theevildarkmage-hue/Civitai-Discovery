from pathlib import Path

import pytest
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.gallery_taste import Candidate, order_for_you
from gallery_fixture import DAY


def test_emerging_keeps_zero_and_999_matched_or_reacted_but_not_unknown_or_1000() -> None:
    candidates = (
        Candidate("removed-own", 1, 20, followers=1, own=True, recent_match=99),
        Candidate("removed-followed", 2, 1, followers=2, followed=True, reaction_match=100),
        Candidate("removed-unknown", 3, 1, followers=None, recent_match=8),
        Candidate("removed-at-limit", 4, 1, followers=1_000, reaction_match=9),
        Candidate("reacted-nine", 5, 1, followers=999, reacted=9, reaction_match=1),
        Candidate("zero", 6, 1, followers=0, recent_match=1, model_share=0.25),
        Candidate("under", 7, 49, followers=998, reaction_match=2),
    )
    assert [row.artwork for row in order_for_you(candidates, emerging=True)] == [6, 5, 7]


@pytest.mark.parametrize("threshold", (50, 100, 150, 200))
def test_volume_exclusion_is_inclusive_at_each_legacy_threshold(
    tmp_path: Path, threshold: int
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    morning = Window.on(DAY, "morning")
    archive.queue((morning,), ratings=(1,))
    index = 0
    columns = []
    for creator, count in (
        ("Below", threshold - 1),
        ("Exactly", threshold),
        ("Over", threshold + 1),
    ):
        for offset in range(count):
            index += 1
            columns.append(
                Artwork(
                    index,
                    morning.start_ms + index,
                    creator.upper() if offset % 2 else creator,
                    media_type="video" if offset % 2 else "image",
                    rating=1,
                    availability="available",
                    reactions=800,
                ).columns("emerging-fixture", 1)
            )
    with archive.write() as db:
        db.executemany(UPSERT, columns)
        db.execute("UPDATE feeds SET status='complete'")
    gallery = ArchiveGallery(archive)
    off = GalleryWindow(DAY, "morning")
    on = GalleryWindow(DAY, "morning", volume_limit=threshold)
    assert {row.key for row in gallery.covers(off, ("PG",))} == {"below", "exactly", "over"}
    limited = gallery.covers(on, ("PG",))
    assert [(row.key, row.works) for row in limited] == [("below", threshold - 1)]
    assert gallery.summary(on, ("PG",), frozenset({"below"})) == {
        "artists": 1,
        "images": threshold // 2,
        "videos": threshold // 2 - 1,
        "accountHidden": 0,
        "pendingPolicy": 0,
        "preferenceHidden": 2,
    }
