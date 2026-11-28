from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.content_policy import ArtworkTags, Audience, Rules, Switches
from discovery_core.gallery_paging import GalleryPageExpired, GalleryPaging, PagingScope


def test_paging_receipt_keeps_exact_order_and_fails_closed_on_scope_change() -> None:
    now = [0.0]
    paging = GalleryPaging(clock=lambda: now[0])
    scope = PagingScope(
        "daily-gallery",
        "approval",
        3,
        "2024-11-03",
        "morning",
        "all",
        (),
        ("PG",),
        "policy",
        "popular",
    )
    candidates = [{"id": n, "creator": f"Synthetic {n}"} for n in range(40, 0, -1)]
    impostor = {"id": 28, "creator": "Late replacement"}
    token = paging.begin(
        scope, [*candidates, impostor, *candidates[:12]], {"counts": {"artists": 40}}
    )
    page, meta, more = paging.page(token, scope, 12)
    assert [card["id"] for card in page] == list(range(28, 16, -1))
    assert meta == {"counts": {"artists": 40}} and more
    assert page[0] == {"id": 28, "creator": "Synthetic 28"}
    last, _, further = paging.page(token, scope, 36)
    assert [card["id"] for card in last] == [4, 3, 2, 1] and not further
    for change in (
        replace(scope, owner=4),
        replace(scope, approval="changed"),
        replace(scope, content_key="changed"),
        replace(scope, media="video"),
        replace(scope, day="2024-11-02"),
        replace(scope, mode="new"),
        replace(scope, ratings=("PG-13",)),
        replace(scope, models=("SDXL",)),
        replace(scope, volume_limit=50),
    ):
        with pytest.raises(GalleryPageExpired):
            paging.page(token, change, 12)
    now[0] = 1210
    with pytest.raises(GalleryPageExpired):
        paging.page(token, scope, 12)


def test_gallery_counts_distinguish_available_hidden_and_unverified_artwork(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    day = date(2024, 11, 3)
    period = Window.on(day, "morning")
    with archive.write() as db:
        db.executemany(
            UPSERT,
            [
                Artwork(
                    1,
                    period.start_ms,
                    "MixedArtist",
                    11,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1),
                Artwork(
                    2,
                    period.start_ms + 1,
                    "mixedartist",
                    11,
                    media_type="video",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1),
                Artwork(
                    3,
                    period.start_ms + 2,
                    "HiddenArtist",
                    12,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1),
                Artwork(
                    4,
                    period.start_ms + 3,
                    "AwaitingArtist",
                    13,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1),
                Artwork(
                    5,
                    period.start_ms + 4,
                    "OutOfRange",
                    14,
                    media_type="image",
                    rating=4,
                    availability="available",
                ).columns("fixture", 1),
            ],
        )
    rules = Rules(
        owner=7,
        generation="1" * 32,
        imported_at=0,
        creators=frozenset({12}),
        creator_names=frozenset(),
        unnamed_creator=False,
        images=frozenset({1}),
        unknown_images=frozenset(),
        implicit=frozenset(),
        tags=frozenset({30}),
        tag_names=frozenset(),
        known_tags=frozenset({30}),
        rating_tags=frozenset(),
    )
    audience = Audience.from_rules(rules, Switches(), 1, {2: ArtworkTags()})
    gallery = ArchiveGallery(archive)
    selected = GalleryWindow(day, "morning", audience=audience)
    view = gallery.popular(selected, ["PG"], 0, False)
    assert view["counts"] == {
        "artists": 1,
        "images": 0,
        "videos": 1,
        "accountHidden": 1,
        "pendingPolicy": 1,
        "preferenceHidden": 0,
    }
    assert (
        gallery.popular(
            replace(selected, audience=Audience(None, Switches(), required=True)), ["PG"], 0, False
        )["counts"]
        is None
    )

    # The selected v3 archive counts both media types when applying its threshold.
    selected = replace(selected, volume_limit=50)
    with archive.write() as db:
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    period.start_ms + ident,
                    "mixedartist",
                    11,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1)
                for ident in range(6, 55)
            ],
        )
    selected = replace(
        selected,
        audience=Audience.from_rules(
            rules, Switches(), 1, dict.fromkeys([2, *range(6, 55)], ArtworkTags())
        ),
    )
    excluded = gallery.popular(selected, ["PG"], 0, False)
    assert excluded["cards"] == [] and excluded["counts"] == {
        "artists": 0,
        "images": 0,
        "videos": 0,
        "accountHidden": 1,
        "pendingPolicy": 1,
        "preferenceHidden": 1,
    }
    assert not gallery.covers(selected, ["PG"])
    included = replace(selected, volume_limit=100)
    assert [cover.key for cover in gallery.covers(included, ["PG"])] == ["mixedartist"]
    assert gallery.summary(included, ["PG"], frozenset({"mixedartist"})) == {
        "artists": 1,
        "images": 49,
        "videos": 1,
        "accountHidden": 1,
        "pendingPolicy": 1,
        "preferenceHidden": 0,
    }
