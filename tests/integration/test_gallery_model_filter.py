from pathlib import Path

from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.gallery_models import model_labels
from gallery_fixture import CDN, DAY, gallery_fixture


def test_model_gate_reselects_cover_before_ranking_navigation_and_media(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET base_model='MiniMax H3YuE2-3B' WHERE id=1")
        db.execute("UPDATE metadata SET base_model='Illustrious' WHERE id=2")
        db.execute("UPDATE metadata SET base_model='Secret Model' WHERE id=7")
    gallery = ArchiveGallery(archive)
    window = GalleryWindow(DAY, "all", "YuE2-3B")
    page = gallery.popular(window, ("PG",), 0, True)
    assert page["models"] == ["Illustrious", "MiniMax H3", "YuE2-3B"]
    assert page["model"] == "YuE2-3B"
    assert page["cards"] == [
        {
            "id": 1,
            "creator": "DAILYTOTAL",
            "media_type": "image",
            "hasMedia": True,
            "reactions": 60,
            "works": 1,
            "stats": {},
            "position": 1,
        }
    ]
    assert [cover.artwork for cover in gallery.covers(window, ("PG",))] == [1]
    all_covers = gallery.covers(GalleryWindow(DAY, "all"), ("PG",))
    assert gallery.visible_covers(window, ("PG",), all_covers) == set()
    assert gallery.artwork(window, ("PG",), 2, True) is None
    detail = gallery.artwork(window, ("PG",), 1, True)
    assert detail is not None and detail["newer"] is None and detail["older"] is None
    assert gallery.media(window, ("PG",), 2) is None
    assert gallery.media(window, ("PG",), 1) == (CDN, "image")
    assert gallery.popular(GalleryWindow(DAY, "all", "YuE2"), ("PG",), 0, False)["cards"] == []


def test_alias_resolution_never_guesses_an_arbitrary_prefix() -> None:
    assert model_labels("MiniMax H3YuE2-3B") == ("MiniMax H3", "YuE2-3B")
    assert model_labels("custom-Pony") == ("custom-Pony",)
    assert model_labels("Pony | Pony | Unknown") == ("Pony",)
    assert model_labels("Unrecognized | New Style") == ("Unrecognized", "New Style")
    assert model_labels("Unknown") == model_labels(None) == model_labels("a\x00b") == ()
