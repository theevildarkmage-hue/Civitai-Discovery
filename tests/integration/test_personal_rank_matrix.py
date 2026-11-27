from pathlib import Path

import pytest
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryOrder, GalleryWindow
from discovery_core.social_snapshots import SocialSnapshot
from gallery_fixture import DAY
from social_fixture import OWNER


@pytest.mark.parametrize(
    ("follows", "reacted", "expected_followed", "expected_new"),
    [
        ({451, 452}, {491}, [5, 3, 7, 4, 1, 2, 6], [1, 2, 6]),
        ({451, 452}, set(), [5, 3, 7, 1, 2, 4, 6], [1, 2, 4, 6]),
        (set(), {491}, [5, 4, 1, 2, 3, 6, 7], [1, 2, 3, 6, 7]),
        (set(), set(), [1, 2, 3, 4, 5, 6, 7], [1, 2, 3, 4, 5, 6, 7]),
    ],
)
def test_followed_and_new_rank_by_the_pinned_gallery_views_matrix(
    tmp_path: Path,
    follows: set[int],
    reacted: set[int],
    expected_followed: list[int],
    expected_new: list[int],
) -> None:
    # Exact seven named creators, source ordering and reaction totals from v3's
    # tests/gallery_views.py. Stable v4 account IDs replace legacy username joins.
    archive = Archive(tmp_path / "archive.sqlite")
    morning = Window.on(DAY, "morning")
    entries = [
        ("Popular", 300, 501),
        ("Mid", 40, 502),
        ("Followed_One", 9, 451),
        ("Reacted_One", 5, 491),
        ("Me", 3, OWNER),
        ("Unknown_A", 2, 503),
        ("Followed_Two", 1, 452),
    ]
    with archive.write() as db:
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    morning.start_ms + (ident - 1) // 4 * 3600000,
                    name,
                    creator,
                    media_type="image",
                    rating=1,
                    reactions=reactions,
                    availability="available",
                ).columns("fixture", 1)
                for ident, (name, reactions, creator) in enumerate(entries, 1)
            ],
        )
    snap = SocialSnapshot(
        owner=OWNER,
        generation="7" * 32,
        completed=0,
        followed=frozenset(follows),
        reacted=frozenset(reacted),
        names=frozenset({"reacted_one"}) if reacted else frozenset(),
        works=len(reacted),
    )
    gallery = ArchiveGallery(archive)
    selected = GalleryWindow(DAY, "morning")
    followed = gallery.popular(selected, ["PG"], 0, False, GalleryOrder("followed", snap, "Me"))
    new = gallery.popular(selected, ["PG"], 0, False, GalleryOrder("new", snap, "Me"))
    assert isinstance(followed["cards"], list) and isinstance(new["cards"], list)
    assert [card["id"] for card in followed["cards"]] == expected_followed
    assert [card["id"] for card in new["cards"]] == expected_new
