"""Allowlist deliberately portable v3 preferences rather than copying a profile file."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .legacy_archive_source import LegacySourceError

MAX_PREFERENCES = 64 * 1024
RATINGS = {1: "PG", 2: "PG-13", 4: "R", 8: "X", 16: "XXX"}
CEILINGS = {"Soft": (1, 2), "Mature": (1, 2, 4), "X": (1, 2, 4, 8, 16)}
CAPTURE = {"Soft": "safe", "Mature": "mature", "X": "all"}
SWITCHES = {
    "applyAccountFilters": "apply_account_filters",
    "applyImageFilters": "apply_artwork_filters",
    "applyTagFilters": "apply_tag_filters",
    "detailVideoSound": "detail_video_sound",
    "hideHighVolumeCreators": "hide_high_volume_creators",
    "checkForUpdates": "check_for_updates",
}


@dataclass(frozen=True)
class LegacyPreferences:
    fingerprint: str
    core: dict[str, object]
    gallery: dict[str, object]
    restore_collection_needs_consent: bool

    def projection(self) -> dict[str, object]:
        return {
            "preferenceCount": len(self.core) + len(self.gallery),
            "collectionConsentRequired": self.restore_collection_needs_consent,
        }


def prepare_preferences(path: Path) -> LegacyPreferences:
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise LegacySourceError("Choose a regular v3 Settings export.")
    with path.open("rb") as handle:
        raw = handle.read(MAX_PREFERENCES + 1)
    if len(raw) > MAX_PREFERENCES:
        raise LegacySourceError("The v3 Settings export is too large.")
    try:
        prefs = json.loads(raw)
    except ValueError, RecursionError:
        raise LegacySourceError("The v3 Settings export is not readable.") from None
    if not isinstance(prefs, dict):
        raise LegacySourceError("Choose a supported v3 Settings export.")
    core: dict[str, object] = {
        dst: value for src, dst in SWITCHES.items() if type(value := prefs.get(src)) is bool
    }
    gallery: dict[str, object] = {}
    levels = prefs.get("browsingLevels")
    configured = prefs.get("contentRating")
    if (
        isinstance(levels, list)
        and levels
        and all(type(level) is int and level in RATINGS for level in levels)
    ):
        selected = tuple(level for level in RATINGS if level in levels)
    elif isinstance(configured, str) and configured in CEILINGS:
        selected = CEILINGS[configured]
    else:
        selected = ()
    if selected:
        core["preview_ratings"] = tuple(RATINGS[level] for level in selected)

    fields = {
        "highVolumeThreshold": ("high_volume_threshold", (50, 100, 150, 200)),
        "autoCaptureHours": ("collection_hours", (12, 24)),
    }
    for source, (target, allowed) in fields.items():
        if type(value := prefs.get(source)) is int and value in allowed:
            core[target] = value
    minute = prefs.get("autoCaptureMinute")
    if "autoCaptureMinute" in prefs and (
        minute is None or type(minute) is int and 0 <= minute < 1440
    ):
        core["collection_minute"] = minute
    coverage = prefs.get("captureCoverage")
    if isinstance(coverage, str) and coverage in CAPTURE:
        core["collection_coverage"] = CAPTURE[coverage]
    if prefs.get("autoCapture") is False:
        core["collection_auto"] = False
    if type(dim := prefs.get("dimSeenCards")) is bool:
        gallery["viewed_presentation"] = "dim" if dim else "show"
    if (media := prefs.get("mediaType")) in ("all", "image", "video"):
        gallery["media_type"] = media

    # Network bind, capture seed, authentication, trial keys, diagnostic paths and
    # superseded ranking knobs never enter migration data. An enabled schedule is
    # shown for separate consent rather than starting unattended work on import.
    return LegacyPreferences(
        hashlib.sha256(raw).hexdigest(), core, gallery, prefs.get("autoCapture") is True
    )
