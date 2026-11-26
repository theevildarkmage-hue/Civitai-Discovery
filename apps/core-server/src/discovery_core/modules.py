"""Registry and broker for typed, non-executable extension packages."""

import hashlib
import threading
import time
from collections import deque
from collections.abc import Callable
from itertools import islice
from pathlib import Path

from pydantic import ValidationError

from .archive_gallery import ArchiveGallery, GalleryWindow
from .module_contracts import ModuleCommand, ModulePackage, ModulePreferences
from .module_jobs import JobLedger
from .state import Recovery, SettingsStore, atomic_write

MAX_PACKAGE_BYTES = 48 * 1024
MAX_PACKAGES = 64


class ModuleUnavailable(ValueError):
    pass


class ModuleRegistry:
    def __init__(
        self,
        root: Path,
        settings: SettingsStore,
        recovery: Recovery,
        previews: Callable[[int], list[dict[str, object]]],
        gallery: ArchiveGallery | None = None,
    ) -> None:
        self.root = root
        self.settings = settings
        self.recovery = recovery
        self.previews = previews
        self.archive_gallery = gallery
        self.lock = threading.RLock()
        self.policy: Callable[[str], bool] = lambda _: True
        self.jobs = JobLedger(self.root / "module-jobs.json")
        self.initialize()

    def initialize(self) -> None:
        import json

        self.packages: dict[str, ModulePackage] = {}
        self.rejected = 0
        self.events: deque[tuple[str, str]] = deque(maxlen=32)
        self.event_at: dict[str, float] = {}
        self.active: set[str] = set()
        self.bindings: dict[str, str] = {}
        location = self.root / "modules"
        self.activation = self.root / "modules-active.json"
        if location.is_dir() and not location.is_symlink() and not location.is_junction():
            for index, folder in enumerate(sorted(islice(location.iterdir(), MAX_PACKAGES + 1))):
                if index >= MAX_PACKAGES:
                    self.rejected += 1
                    break
                try:
                    spec = self._read(folder)
                    if spec.id != folder.name or spec.id in self.packages:
                        raise ModuleUnavailable("Module package identity mismatch.")
                    self.packages[spec.id] = spec
                    self.settings.schemas[spec.id] = ModulePreferences
                except OSError, ModuleUnavailable, ValidationError:
                    self.rejected += 1
        try:
            if self.activation.stat().st_size > 8192 or self.activation.is_symlink():
                return
            active = json.loads(self.activation.read_bytes())
            if isinstance(active, dict):
                self.active = {
                    name
                    for name, permissions in active.items()
                    if name in self.packages and permissions == self._approval(self.packages[name])
                }
        except OSError, ValueError:
            pass

    def _approval(self, package: ModulePackage) -> str:
        return hashlib.sha256(
            (self.bindings.get(package.id, "") + package.model_dump_json()).encode()
        ).hexdigest()

    def restore_approval(self, name: str) -> None:
        import json

        self.active.discard(name)
        if not self.activation.exists() or self.activation.is_symlink():
            return
        try:
            with self.activation.open("rb") as file:
                raw = file.read(8193)
            if len(raw) > 8192:
                return
            rows = json.loads(raw)
        except OSError, ValueError:
            return
        if isinstance(rows, dict) and rows.get(name) == self._approval(self.packages[name]):
            self.active.add(name)

    def revoke_approval(self, name: str) -> None:
        import json

        with self.lock:
            active = self.active - {name}
            state = {key: self._approval(self.packages[key]) for key in sorted(active)}
            atomic_write(self.activation, json.dumps(state, separators=(",", ":")))
            self.active = active

    @staticmethod
    def _read(folder: Path) -> ModulePackage:
        package = folder / "app.json"
        if (
            folder.is_symlink()
            or folder.is_junction()
            or not folder.is_dir()
            or package.is_symlink()
            or not package.is_file()
            or {p.name for p in islice(folder.iterdir(), 2)} != {"app.json"}
        ):
            raise ModuleUnavailable("Only data-only app.json packages can run.")
        with package.open("rb") as handle:
            data = handle.read(MAX_PACKAGE_BYTES + 1)
        if len(data) > MAX_PACKAGE_BYTES:
            raise ModuleUnavailable("Module package is too large.")
        return ModulePackage.model_validate_json(data)

    def _enabled(self, app: str) -> bool:
        return app in self.active and not self.recovery.load().safe_mode and self.policy(app)

    def run_jobs(self, now: int, authorized: Callable[[], bool]) -> int:
        if not self.jobs.running.acquire(blocking=False):
            return 0
        try:
            with self.lock:
                rows = self.jobs.read()
                due = []
                for name in sorted(self.active):
                    pkg = self.packages[name]
                    if pkg.job is None or not self._enabled(name):
                        continue
                    receipt = rows.get(name)
                    if (
                        receipt
                        and receipt.digest == self._approval(pkg)
                        and now < receipt.at + pkg.job.every_hours * 3600
                    ):
                        continue
                    due.append(pkg)
                    if len(due) == 2:
                        break
            if not due or not authorized():
                return 0
            with self.lock:
                rows = {key: value for key, value in rows.items() if key in self.packages}
                completed = 0
                for pkg in due:
                    if not self._enabled(pkg.id):
                        continue
                    revision = self.settings.read().revision
                    rows[pkg.id] = self.jobs.measure(
                        now,
                        self._approval(pkg),
                        revision,
                        lambda: min(12, len(self.previews(12))),
                    )
                    completed += 1
                if completed:
                    self.jobs.save(rows)
                return completed
        finally:
            self.jobs.running.release()

    def _gallery_for(self, app: str) -> tuple[ArchiveGallery, bool]:
        if not self._enabled(app) or self.archive_gallery is None:
            raise ModuleUnavailable("App gallery is unavailable.")
        package = self.packages[app]
        blocks = [block for block in package.screen if block.kind == "gallery"]
        if "archive.gallery" not in package.permissions or not blocks:
            raise ModuleUnavailable("App gallery is unavailable.")
        return self.archive_gallery, any(block.media for block in blocks)

    def gallery(self, app: str, window: GalleryWindow, offset: int) -> dict[str, object]:
        with self.lock:
            gallery, media = self._gallery_for(app)
            return gallery.popular(window, self.settings.read().core.preview_ratings, offset, media)

    def gallery_artwork(self, app: str, window: GalleryWindow, artwork: int) -> dict[str, object]:
        with self.lock:
            gallery, media = self._gallery_for(app)
            selected = gallery.artwork(
                window, self.settings.read().core.preview_ratings, artwork, media
            )
            if selected is None:
                raise ModuleUnavailable("Artwork is unavailable.")
            return selected

    def media_source(
        self, app: str, artwork: int, window: GalleryWindow | None = None
    ) -> tuple[str, str]:
        with self.lock:
            if not self._enabled(app):
                raise ModuleUnavailable("App media is unavailable.")
            package = self.packages[app]
            if "archive.media" not in package.permissions:
                raise ModuleUnavailable("App media is unavailable.")
            if window is not None:
                if (
                    self.archive_gallery is None
                    or "archive.gallery" not in package.permissions
                    or not any(b.kind == "gallery" and b.media for b in package.screen)
                ):
                    raise ModuleUnavailable("App media is unavailable.")
                located = self.archive_gallery.media(
                    window, self.settings.read().core.preview_ratings, artwork
                )
                if located is None:
                    raise ModuleUnavailable("App media is unavailable.")
                return located
            maximum = max(
                (b.maximum for b in package.screen if b.kind == "archive" and b.media), default=0
            )
            for row in self.previews(maximum) if maximum else []:
                url, media = row.get("thumbnail"), row.get("media_type")
                if row["id"] == artwork and isinstance(url, str) and media in ("image", "video"):
                    return url, str(media)
            raise ModuleUnavailable("App media is unavailable.")

    def status(self) -> dict[str, object]:
        with self.lock:
            safe = self.recovery.load().safe_mode
            return {
                "safeMode": safe,
                "optional": [
                    {
                        "id": spec.id,
                        "name": spec.name,
                        "summary": spec.summary,
                        "version": spec.version,
                        "permissions": spec.permissions,
                        "enabled": spec.id in self.active and not safe and self.policy(spec.id),
                        "blocked": not self.policy(spec.id),
                    }
                    for spec in self.packages.values()
                ],
                "rejected": self.rejected,
            }

    def screen(self, app: str) -> dict[str, object]:
        with self.lock:
            if not self._enabled(app):
                raise ModuleUnavailable("App is unavailable.")
            package = self.packages[app]
            snapshot = self.settings.read()
            preferences = snapshot.modules.get(app, {})
            receipt = self.jobs.read().get(app) if package.job is not None else None
            blocks = []
            for block in package.screen:
                rendered = block.model_dump(mode="json")
                if block.kind == "archive":
                    # Do not pass media URLs or unknown classifications into an extension screen.
                    rendered["cards"] = [
                        {
                            "id": row["id"],
                            "creator": row["creator"],
                            "media_type": row["media_type"],
                            "hasMedia": block.media and isinstance(row.get("thumbnail"), str),
                        }
                        for row in self.previews(block.maximum)
                    ]
                elif block.kind == "capability":
                    rendered["resolved"] = next(
                        (
                            peer.id
                            for peer in self.packages.values()
                            if peer.id != app
                            and block.target in peer.capabilities
                            and self._enabled(peer.id)
                        ),
                        None,
                    )
                blocks.append(rendered)
            return {
                "name": package.name,
                "theme": package.theme,
                "screen": blocks,
                "compact": preferences.get("compact") is True,
                "settingsAllowed": "settings.write" in package.permissions,
                "jobSummary": receipt.count
                if receipt
                and receipt.revision == snapshot.revision
                and receipt.digest == self._approval(package)
                else None,
                "recentEvent": next(
                    (
                        topic
                        for sender, topic in reversed(self.events)
                        if sender != app
                        and topic in package.subscriptions
                        and self._enabled(sender)
                    ),
                    None,
                ),
            }

    def apply(self, command: ModuleCommand) -> None:
        import json

        with self.lock:
            package = self.packages.get(command.app)
            if package is None:
                raise ModuleUnavailable("App is unavailable.")
            if command.op in ("enable", "disable"):
                if command.op == "enable" and (
                    set(command.permissions) != set(package.permissions)
                    or self.recovery.load().safe_mode
                    or not self.policy(package.id)
                ):
                    raise ModuleUnavailable("App permissions must be approved outside Safe Mode.")
                active = set(self.active)
                if command.op == "enable":
                    active.add(package.id)
                else:
                    active.discard(package.id)
                state = {name: self._approval(self.packages[name]) for name in sorted(active)}
                atomic_write(self.activation, json.dumps(state, separators=(",", ":")))
                self.active = active
                return
            if not self._enabled(package.id):
                raise ModuleUnavailable("App is unavailable.")
            if command.op == "settings":
                if command.compact is None or "settings.write" not in package.permissions:
                    raise ModuleUnavailable("App settings permission denied.")
                revision = self.settings.read().revision
                self.settings.update_module(package.id, revision, {"compact": command.compact})
                return
            if (
                "events.publish" not in package.permissions
                or not command.topic
                or not any(
                    item.kind == "event" and item.topic == command.topic for item in package.screen
                )
            ):
                raise ModuleUnavailable("App event permission denied.")
            now = time.monotonic()
            if now - self.event_at.get(package.id, -10.0) < 1.0:
                raise ModuleUnavailable("App event rate exceeded.")
            self.event_at[package.id] = now
            self.events.append((package.id, command.topic))
