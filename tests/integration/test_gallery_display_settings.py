from pathlib import Path

import pytest
from discovery_core.state import CoreSettingsUpdate, SettingsStore


def test_older_settings_and_failed_media_save_keep_the_previous_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    location = tmp_path / "settings.json"
    location.write_text(
        '{"revision":3,"core":{"hide_high_volume_creators":false,"high_volume_threshold":150}}',
        encoding="utf-8",
    )
    store = SettingsStore(location)
    old = store.read()
    assert old.revision == 3 and not old.core.collection_auto and old.gallery_media == {}
    assert old.core.preview_ratings == ("PG", "PG-13")
    assert (
        old.core.apply_account_filters
        and old.core.apply_artwork_filters
        and old.core.apply_tag_filters
    )
    assert store.update_gallery_media("daily-gallery", "video", if_missing=True) == ("video", True)
    assert store.update_gallery_media("daily-gallery", "image", if_missing=True) == ("video", True)
    upgraded = store.update_core(
        CoreSettingsUpdate.model_validate({"revision": 4, "values": {"theme": "dark"}})
    )
    assert (
        not upgraded.core.hide_high_volume_creators and upgraded.core.high_volume_threshold == 150
    )
    assert upgraded.gallery_media == {"daily-gallery": "video"} and upgraded.core.theme == "dark"
    before = location.read_bytes()

    def failed_write(_path: Path, _values: str) -> None:
        raise OSError("Fixture cannot commit.")

    monkeypatch.setattr("discovery_core.state.atomic_write", failed_write)
    with pytest.raises(OSError, match="Fixture cannot commit"):
        store.update_gallery_media("daily-gallery", "image", if_missing=False)
    assert location.read_bytes() == before and SettingsStore(location).read() == upgraded
