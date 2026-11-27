import json
from pathlib import Path

import pytest
from discovery_core.legacy_archive_source import LegacySourceError
from discovery_core.legacy_preferences import MAX_PREFERENCES, prepare_preferences


def test_transfer_preferences_accepts_only_documented_portable_v3_fields(tmp_path: Path) -> None:
    source = tmp_path / "settings.json"
    value = {
        "applyAccountFilters": True,
        "applyImageFilters": False,
        "applyTagFilters": True,
        "detailVideoSound": False,
        "hideHighVolumeCreators": False,
        "highVolumeThreshold": 150,
        "browsingLevels": [4, 1, 4],
        "autoCapture": True,
        "autoCaptureHours": 24,
        "autoCaptureMinute": 370,
        "captureCoverage": "Mature",
        "checkForUpdates": False,
        "dimSeenCards": False,
        "mediaType": "video",
        "allowLanAccess": True,
        "captureSeed": 512,
        "emergingReactionLimit": 20,
        "oldSession": "never copied",
    }
    source.write_text(json.dumps(value), encoding="utf-8")
    original = source.read_bytes()
    transfer = prepare_preferences(source)
    assert transfer.core == {
        "apply_account_filters": True,
        "apply_artwork_filters": False,
        "apply_tag_filters": True,
        "detail_video_sound": False,
        "check_for_updates": False,
        "hide_high_volume_creators": False,
        "high_volume_threshold": 150,
        "preview_ratings": ("PG", "R"),
        "collection_hours": 24,
        "collection_minute": 370,
        "collection_coverage": "mature",
    }
    assert transfer.gallery == {"viewed_presentation": "show", "media_type": "video"}
    assert transfer.restore_collection_needs_consent
    assert source.read_bytes() == original


def test_old_explicit_ceiling_and_disabled_schedule_are_retained_without_inferred_access(
    tmp_path: Path,
) -> None:
    source = tmp_path / "settings.json"
    source.write_text(
        '{"contentRating":"Soft","browsingLevels":[true],"autoCapture":false,"autoCaptureMinute":true}',
        encoding="utf-8",
    )
    plan = prepare_preferences(source)
    assert plan.core == {"preview_ratings": ("PG", "PG-13"), "collection_auto": False}
    assert not plan.restore_collection_needs_consent


@pytest.mark.parametrize("invalid", [b"[]", b"{", b"{" + b" " * MAX_PREFERENCES])
def test_bad_legacy_preference_sources_never_produce_a_transfer(
    tmp_path: Path, invalid: bytes
) -> None:
    source = tmp_path / "settings.json"
    source.write_bytes(invalid)
    with pytest.raises(LegacySourceError):
        prepare_preferences(source)
