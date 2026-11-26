import json
from pathlib import Path

import pytest
from discovery_core.archive_gallery import (
    ArchiveGallery,
    GalleryNavigation,
    GalleryWindow,
    reaction_counts,
)
from discovery_core.module_contracts import ModulePackage
from gallery_fixture import CDN, DAY, gallery_fixture
from pydantic import ValidationError


def test_artist_card_reactions_only_surface_bounded_public_totals() -> None:
    assert reaction_counts(
        '{"likeCount":3,"heartCount":false,"laughCount":-1,"cryCount":0,"other":"omit"}'
    ) == {"likeCount": 3, "cryCount": 0}
    assert reaction_counts('{"heartCount":2147483648}') == {}


def test_popular_is_total_first_cover_is_best_and_filters_precede_paging(tmp_path: Path) -> None:
    gallery = ArchiveGallery(gallery_fixture(tmp_path))
    first = gallery.popular(GalleryWindow(None, "all"), ["PG", "PG-13"], 0, True)
    assert first["coverage"] == "complete" and first["day"] == DAY.isoformat()
    assert first["hasNext"] is True
    cards = first["cards"]
    assert isinstance(cards, list) and len(cards) == 12
    assert [card["creator"] for card in cards[:4]] == [
        "NewestTie",
        "DailyTotal",
        "SingleHit",
        "EveningCreator",
    ]
    assert cards[1] == {
        "id": 2,
        "creator": "DailyTotal",
        "media_type": "image",
        "hasMedia": True,
        "works": 2,
        "reactions": 120,
        "stats": {},
        "position": 1,
    }
    assert CDN not in str(first)
    second = gallery.popular(GalleryWindow(DAY, "all"), ["PG"], 12, False)
    assert second["hasNext"] is False
    assert isinstance(second["cards"], list) and len(second["cards"]) == 5
    assert {c["id"] for c in cards}.isdisjoint(c["id"] for c in second["cards"])

    morning = gallery.popular(GalleryWindow(DAY, "morning"), ["PG", "XXX"], 0, False)
    assert morning["coverage"] == "partial"
    assert isinstance(morning["cards"], list) and morning["cards"][0]["id"] == 7
    assert morning["cards"][0]["hasMedia"] is False
    evening = gallery.popular(GalleryWindow(DAY, "evening"), ["PG"], 0, True)
    assert isinstance(evening["cards"], list) and [c["id"] for c in evening["cards"]] == [5]
    detail = gallery.artwork(GalleryWindow(DAY, "all"), ["PG"], 2, True)
    assert detail is not None and detail["older"] == 1 and detail["newer"] is None
    assert gallery.artwork(GalleryWindow(DAY, "all"), ["PG"], 7, True) is None
    assert gallery.artwork(GalleryWindow(DAY, "evening"), ["PG"], 2, True) is None
    assert gallery.media(GalleryWindow(DAY, "evening"), ["PG"], 2) is None
    assert gallery.media(GalleryWindow(DAY, "all"), ["PG"], 7) is None
    assert gallery.media(GalleryWindow(DAY, "all"), ["XXX"], 7) == (CDN, "image")
    assert gallery.media(GalleryWindow(DAY, "all"), ["PG"], 9) is None
    assert gallery.popular(GalleryWindow(DAY, "all"), [], 0, True)["cards"] == []


def test_carousel_is_scoped_to_current_creator_window_and_policy(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET creator='DAILYTOTAL' WHERE id=7")
    gallery = ArchiveGallery(archive)
    window = GalleryWindow(DAY, "all")

    cases: tuple[tuple[int, GalleryNavigation, int], ...] = (
        (2, "newer", 1),
        (1, "older", 2),
        (2, 2, 1),
        (1, 1, 2),
    )
    for anchor, navigation, expected in cases:
        target = gallery.artwork(window, ["PG"], anchor, True, navigation)
        assert target is not None and target["id"] == expected
    assert gallery.artwork(window, ["PG"], 2, True, 3) is None
    assert gallery.artwork(window, ["PG"], 7, True, 1) is None
    assert gallery.artwork(GalleryWindow(DAY, "evening"), ["PG"], 2, True, "older") is None


def test_gallery_package_requires_separate_capability_and_media_consent() -> None:
    data = Path("modules/daily-gallery/app.json").read_bytes()
    spec = ModulePackage.model_validate_json(data)
    assert spec.screen[0].kind == "gallery"
    for permission, message in (
        ("archive.gallery", "Gallery blocks require"),
        ("archive.media", "Media-enabled blocks require"),
        ("gallery.personal", "Personal views require"),
        ("gallery.recommend", "Recommendation views require"),
        ("gallery.actions", "Gallery actions require"),
        ("gallery.history", "Gallery history requires"),
    ):
        document = spec.model_dump(mode="json")
        document["permissions"].remove(permission)
        with pytest.raises(ValidationError, match=message):
            ModulePackage.model_validate_json(json.dumps(document))
