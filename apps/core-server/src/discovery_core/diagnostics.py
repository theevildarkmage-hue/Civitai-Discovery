"""Bounded, allowlisted local events. No raw errors, identifiers or filesystem paths."""

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

Event = Literal[
    "startup",
    "settings_saved",
    "safe_mode_enabled",
    "safe_mode_disabled",
    "shutdown",
    "civitai_provider_verified",
    "capture_requested",
    "capture_scheduled",
    "capture_retry_wait",
    "capture_worker_fault",
    "module_job_worker_fault",
    "module_catalog_worker_fault",
    "module_update_worker_fault",
    "module_idle_worker_fault",
    "archive_staging_cleanup_incomplete",
    "optional_local_store_unavailable",
    "archive_recovery_required",
    "recommendation_tag_cache_unavailable",
]
EVENTS = frozenset(
    {
        "startup",
        "settings_saved",
        "safe_mode_enabled",
        "safe_mode_disabled",
        "shutdown",
        "civitai_provider_verified",
        "capture_requested",
        "capture_scheduled",
        "capture_retry_wait",
        "capture_worker_fault",
        "module_job_worker_fault",
        "module_catalog_worker_fault",
        "module_update_worker_fault",
        "module_idle_worker_fault",
        "archive_staging_cleanup_incomplete",
        "optional_local_store_unavailable",
        "archive_recovery_required",
        "recommendation_tag_cache_unavailable",
    }
)


class Diagnostics:
    def __init__(self, root: Path, *, max_bytes: int = 64 * 1024) -> None:
        self.latest = root / "diagnostics.jsonl"
        self.previous = root / "diagnostics.previous.jsonl"
        self.max_bytes = max_bytes
        self.lock = threading.Lock()

    def append(self, code: Event) -> None:
        if code not in EVENTS:
            raise ValueError("Unknown diagnostic event.")
        record = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "code": code}
        data = (json.dumps(record, separators=(",", ":")) + "\n").encode()
        with self.lock:
            self.latest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.latest.exists() and self.latest.stat().st_size + len(data) > self.max_bytes:
                self.latest.replace(self.previous)
            with self.latest.open("ab") as output:
                output.write(data)

    def export(self) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        with self.lock:
            for path in (self.previous, self.latest):
                try:
                    with path.open("rb") as handle:
                        blob = handle.read(self.max_bytes)
                except FileNotFoundError:
                    continue
                for line in blob.splitlines():
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict) or event.get("code") not in EVENTS:
                            continue
                        at = datetime.fromisoformat(event["at"])
                        if at.tzinfo is None:
                            continue
                        result.append({"at": at.astimezone(UTC).isoformat(), "code": event["code"]})
                    except TypeError, ValueError, KeyError:
                        continue
        return result
