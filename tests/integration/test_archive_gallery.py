import hashlib
import json
from pathlib import Path

import pytest
from discovery_core.archive import UPSERT, Artwork
from discovery_core.archive_gallery import (
    ArchiveGallery,
    GalleryNavigation,
    GalleryWindow,
    reaction_counts,
)
from discovery_core.module_contracts import ModulePackage
from discovery_core.modules import ModuleRegistry
from discovery_core.state import Recovery, SettingsStore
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


def test_negative_legacy_popular_score_does_not_subtract_from_creator_total(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET reactions=-7 WHERE id=1")
    result = ArchiveGallery(archive).popular(GalleryWindow(DAY, "all"), ["PG"], 0, False)
    cards = result["cards"]
    assert isinstance(cards, list)
    daily = next(card for card in cards if card["creator"] == "DailyTotal")
    assert daily["works"] == 2 and daily["reactions"] == 60 and daily["id"] == 2


def test_popular_page_keeps_viewed_top_creator_after_all_unseen_creators(tmp_path: Path) -> None:
    gallery = ArchiveGallery(gallery_fixture(tmp_path))
    window = GalleryWindow(DAY, "all")
    observed = []

    def history(day: object) -> frozenset[str]:
        observed.append(day)
        return frozenset({"newesttie"})

    before = gallery.popular(window, ["PG"], 0, False)["cards"]
    assert isinstance(before, list) and before[0]["creator"] == "NewestTie"
    first = gallery.popular(window, ["PG"], 0, False, viewed_creators=history)["cards"]
    last = gallery.popular(window, ["PG"], 12, False, viewed_creators=history)["cards"]
    assert isinstance(first, list) and isinstance(last, list)
    assert first[0]["creator"] == "DailyTotal"
    assert all(row["creator"] != "NewestTie" for row in first + last[:-1])
    assert last[-1]["creator"] == "NewestTie"
    assert observed == [DAY, DAY]


def test_archived_model_metadata_is_available_past_one_local_batch(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    model_ids = list(range(1000, 1110))
    with archive.write() as db:
        db.executemany(
            UPSERT,
            (
                Artwork(ident, ident, "Fixture", model_versions=(ident + 1,)).columns("fixture", 1)
                for ident in model_ids
            ),
        )
    assert ArchiveGallery(archive).cover_models(tuple(model_ids)) == {
        ident: (ident + 1,) for ident in model_ids
    }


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


def test_media_projection_precedes_rank_covers_navigation_and_delivery(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET media_type='video',base_model='Synthetic video' WHERE id=1")
        db.execute("UPDATE metadata SET base_model='Synthetic still' WHERE id=2")
    gallery = ArchiveGallery(archive)
    video = GalleryWindow(DAY, "all", media_type="video")
    images = GalleryWindow(DAY, "all", media_type="image")
    ratings = ["PG"]
    result = gallery.popular(video, ratings, 0, True)
    assert result["mediaFilter"] == "video"
    assert result["models"] == ["Synthetic video"]
    cards = result["cards"]
    assert isinstance(cards, list)
    assert [(row["id"], row["works"], row["reactions"]) for row in cards] == [(1, 1, 60), (5, 1, 5)]
    assert [cover.artwork for cover in gallery.covers(video, ratings)] == [1, 5]
    assert gallery.artwork(video, ratings, 2, True) is None
    assert gallery.artwork(video, ratings, 1, True, 2) is None
    assert gallery.visible_artworks(video, ratings, [1, 2]) == ((1, "DAILYTOTAL"),)
    assert gallery.action_target(video, ratings, 2) is None
    assert gallery.media(images, ratings, 5) is None
    still = gallery.popular(images, ratings, 0, True)
    assert still["models"] == ["Synthetic still"]
    assert isinstance(still["cards"], list)
    assert next(row for row in still["cards"] if row["id"] == 2)["reactions"] == 60


def test_media_filter_matches_the_v3_mixed_creator_oracle(tmp_path: Path) -> None:
    # First five synthetic rows of pinned v3 tests/gallery_selection.py. Irrelevant
    # v4 fixture rows are excluded by the same explicit model filter.
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.executemany(
            "UPDATE metadata SET creator=?,media_type=?,base_model=?,reactions=?,rating=? WHERE id=?",
            [
                ("Mixed", "image", "Foo", 1000, 1, 1),
                ("Mixed", "video", "Foo", 1, 1, 2),
                ("Mixed", "video", "Bar", 100, 1, 3),
                ("VideoBest", "video", "Foo", 20, 1, 4),
                ("AboveRating", "video", "Foo", 999, 8, 5),
            ],
        )
    gallery = ArchiveGallery(archive)
    for selection, expected in (
        (GalleryWindow(DAY, "all", "Foo", media_type="video"), [(4, 1, 20), (2, 1, 1)]),
        (GalleryWindow(DAY, "all", "Foo", media_type="image"), [(1, 1, 1000)]),
        (GalleryWindow(DAY, "all", "Foo"), [(1, 2, 1001), (4, 1, 20)]),
        (GalleryWindow(DAY, "all", ("Foo", "Bar"), media_type="video"), [(3, 2, 101), (4, 1, 20)]),
    ):
        rows = gallery.popular(selection, ["PG"], 0, False)["cards"]
        assert isinstance(rows, list)
        assert [(row["id"], row["works"], row["reactions"]) for row in rows] == expected


def test_gallery_package_requires_separate_capability_and_media_consent() -> None:
    data = Path("modules/daily-gallery/app.json").read_bytes()
    spec = ModulePackage.model_validate_json(data)
    assert spec.screen[0].kind == "gallery"
    for permission, message in (
        ("archive.gallery", "Gallery blocks require"),
        ("archive.build", "Building archive periods requires"),
        ("archive.media", "Media-enabled blocks require"),
        ("gallery.personal", "Personal views require"),
        ("gallery.recommend", "Recommendation views require"),
        ("gallery.actions", "Gallery actions require"),
        ("artwork.collections", "Artwork collections require"),
        ("artwork.hide-creator", "Hiding artists requires"),
        ("gallery.history", "Gallery history requires"),
    ):
        document = spec.model_dump(mode="json")
        document["permissions"].remove(permission)
        with pytest.raises(ValidationError, match=message):
            ModulePackage.model_validate_json(json.dumps(document))


def test_archive_build_optional_field_does_not_revoke_v1_gallery_consent(tmp_path: Path) -> None:
    raw = json.loads(Path("modules/daily-gallery/app.json").read_bytes())
    raw["screen"][0].pop("build")
    raw["permissions"].remove("archive.build")
    raw["version"] = "0.7.0"
    old = ModulePackage.model_validate_json(json.dumps(raw))
    canonical = old.model_dump(mode="json")
    canonical["screen"][0].pop("build")
    prior_signature = hashlib.sha256(
        json.dumps(canonical, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    registry = ModuleRegistry(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        Recovery(tmp_path / "boot.json"),
        lambda _: [],
    )
    assert registry._approval(old) == prior_signature
