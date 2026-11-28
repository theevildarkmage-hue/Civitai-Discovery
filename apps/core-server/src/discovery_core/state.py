"""Local application state, settings and recovery receipts."""

import os
import sys
import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, BinaryIO, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .network import validate_port


def append_byte(lock: BinaryIO) -> None:
    if lock.seek(0, os.SEEK_END) == 0:
        lock.write(b"\0")
        lock.flush()
    lock.seek(0)


@contextmanager
def installation_lock(root: Path) -> Iterator[None]:
    """Hold an OS-managed lock across server lifetime, including abrupt exit."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / "server.lock").open("a+b") as lock:
        append_byte(lock)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("This Discovery installation is already in use.") from error
        yield


def atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        if sys.platform != "win32":
            parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
    finally:
        Path(name).unlink(missing_ok=True)


class SettingsConflict(ValueError):
    pass


class CorePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    theme: Literal["system", "dark", "light"] = "system"
    preview_ratings: tuple[Literal["PG", "PG-13", "R", "X", "XXX"], ...] = ("PG", "PG-13")
    port: int = 8907
    collection_hours: Literal[12, 24] = 12
    collection_coverage: Literal["safe", "mature", "all"] = "all"
    collection_auto: bool = True
    collection_minute: Annotated[int, Field(ge=0, lt=1440)] | None = None
    detail_video_sound: bool = True
    check_for_updates: bool = True
    hide_high_volume_creators: bool = True
    high_volume_threshold: Literal[50, 100, 150, 200] = 50
    apply_account_filters: bool = True
    apply_artwork_filters: bool = True
    apply_tag_filters: bool = True

    @field_validator("preview_ratings")
    @classmethod
    def unique_ratings(
        cls, value: tuple[Literal["PG", "PG-13", "R", "X", "XXX"], ...]
    ) -> tuple[Literal["PG", "PG-13", "R", "X", "XXX"], ...]:
        if len(set(value)) != len(value):
            raise ValueError("Choose each browsing level once.")
        return value

    @field_validator("port")
    @classmethod
    def port_is_allowed(cls, value: int) -> int:
        return validate_port(value)


class SettingsDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: Annotated[int, Field(ge=0)] = 0
    core: CorePreferences = Field(default_factory=CorePreferences)
    modules: dict[str, dict[str, object]] = Field(default_factory=dict)
    gallery_media: dict[
        Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{2,39}$")], Literal["all", "image", "video"]
    ] = Field(default_factory=dict, max_length=128)
    gallery_viewed_default: Literal["dim", "show"] | None = None
    legacy_preference_receipt: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class CoreSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: Annotated[int, Field(ge=0)]
    values: CorePreferences


class CapturePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    enabled: bool
    hours: Literal[12, 24]
    coverage: Literal["safe", "mature", "all"]
    minute: Annotated[int, Field(ge=0, lt=1440)] | None

    @classmethod
    def from_core(cls, core: CorePreferences) -> CapturePreferences:
        return cls(
            enabled=core.collection_auto,
            hours=core.collection_hours,
            coverage=core.collection_coverage,
            minute=core.collection_minute,
        )


class CaptureUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: Annotated[int, Field(ge=0)]
    values: CapturePreferences


class SettingsStore:
    def __init__(self, path: Path, schemas: Mapping[str, type[BaseModel]] | None = None):
        self.path = path
        self.schemas = dict(schemas or {})
        self.lock = threading.Lock()

    def read(self) -> SettingsDocument:
        with self.lock:
            return self._read()

    def _read(self) -> SettingsDocument:
        try:
            document = SettingsDocument.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return SettingsDocument()
        # A stored document from before capture scheduling is not a fresh installation.
        # Retain explicit choices and do not start new unattended reads on an upgrade.
        core = document.core
        if "collection_auto" not in core.model_fields_set:
            updates: dict[str, object] = {"collection_auto": False}
            if "collection_coverage" not in core.model_fields_set:
                selected = core.preview_ratings
                updates["collection_coverage"] = (
                    "all"
                    if {"X", "XXX"}.intersection(selected)
                    else "mature"
                    if "R" in selected
                    else "safe"
                )
            return document.model_copy(update={"core": core.model_copy(update=updates)})
        return document

    def update_core(self, update: CoreSettingsUpdate) -> SettingsDocument:
        with self.lock:
            settings = self._check_revision(update.revision)
            incoming = update.values
            retained = {
                field: getattr(settings.core, field)
                for field in (
                    "collection_auto",
                    "collection_minute",
                    "check_for_updates",
                    "hide_high_volume_creators",
                    "high_volume_threshold",
                )
                if field not in incoming.model_fields_set
            }
            return self._save(
                settings.model_copy(update={"core": incoming.model_copy(update=retained)})
            )

    def transfer_v3_preferences(
        self,
        revision: int,
        fingerprint: str,
        portable: dict[str, object],
        gallery: dict[str, object],
    ) -> bool:
        with self.lock:
            existing = self._read()
            if existing.legacy_preference_receipt == fingerprint:
                return False
            if existing.revision != revision:
                raise SettingsConflict("Settings changed. Preview the v3 preferences again.")
            core = CorePreferences.model_validate({**existing.core.model_dump(), **portable})
            media = dict(existing.gallery_media)
            if (choice := gallery.get("media_type")) in ("all", "image", "video") and isinstance(
                choice, str
            ):
                media = {**media, "daily-gallery": choice}
            self._save(
                SettingsDocument.model_validate(
                    {
                        **dict(existing),
                        "core": core,
                        "gallery_media": media,
                        "gallery_viewed_default": gallery.get(
                            "viewed_presentation", existing.gallery_viewed_default
                        ),
                        "legacy_preference_receipt": fingerprint,
                    }
                )
            )
            return True

    def update_capture(self, update: CaptureUpdate) -> SettingsDocument:
        with self.lock:
            settings = self._check_revision(update.revision)
            values = update.values
            core = settings.core.model_copy(
                update={
                    "collection_auto": values.enabled,
                    "collection_hours": values.hours,
                    "collection_coverage": values.coverage,
                    "collection_minute": values.minute,
                }
            )
            return self._save(settings.model_copy(update={"core": core}))

    def update_module(
        self, module_id: str, revision: int, body: dict[str, object]
    ) -> SettingsDocument:
        schema = self.schemas.get(module_id)
        if schema is None:
            raise ValueError("Unknown module settings namespace.")
        values = schema.model_validate(body).model_dump(mode="json")
        with self.lock:
            settings = self._check_revision(revision)
            data = {**settings.modules, module_id: values}
            return self._save(settings.model_copy(update={"modules": data}))

    def _check_revision(self, expected: int) -> SettingsDocument:
        settings = self._read()
        if settings.revision != expected:
            raise SettingsConflict("Settings changed in another tab. Reload before editing.")
        return settings

    def update_gallery_media(
        self, app: str, value: Literal["all", "image", "video"], *, if_missing: bool
    ) -> tuple[Literal["all", "image", "video"], bool]:
        with self.lock:
            document = self._read()
            previous = document.gallery_media.get(app)
            if previous is not None and (previous == value or if_missing):
                return previous, True
            next_values = {**document.gallery_media, app: value}
            updated = SettingsDocument.model_validate(
                {**dict(document), "gallery_media": next_values}
            )
            self._save(updated)
            return value, True

    def remove_module(self, module: str) -> None:
        with self.lock:
            settings = self._read()
            if module in settings.modules or module in settings.gallery_media:
                values = {key: value for key, value in settings.modules.items() if key != module}
                remaining = {
                    key: value for key, value in settings.gallery_media.items() if key != module
                }
                self._save(
                    settings.model_copy(update={"modules": values, "gallery_media": remaining})
                )

    def _save(self, settings: SettingsDocument) -> SettingsDocument:
        saved = settings.model_copy(update={"revision": settings.revision + 1})
        atomic_write(self.path, saved.model_dump_json())
        return saved


class BootReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    pending: bool = False
    interrupted: Annotated[int, Field(ge=0, le=3)] = 0
    safe_mode: bool = False


class BootReceiptDamaged(RuntimeError):
    """A damaged receipt requires deliberate local recovery before enabling apps."""


class Recovery:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.damaged = False

    def load(self) -> BootReceipt:
        if self.damaged:
            return BootReceipt(safe_mode=True)
        try:
            if self.path.is_symlink() or self.path.is_junction():
                raise OSError("Boot receipt is not a regular local file.")
            with self.path.open("rb") as handle:
                data = handle.read(4097)
            if len(data) > 4096:
                raise ValueError("Boot receipt too large.")
            return BootReceipt.model_validate_json(data)
        except FileNotFoundError:
            return BootReceipt()
        except (OSError, ValueError):
            # Preserve the original receipt for recovery. A restart must recheck it.
            self.damaged = True
            return BootReceipt(safe_mode=True)

    def begin(self, *, force: bool = False) -> BootReceipt:
        with self.lock:
            prior = self.load()
            if self.damaged:
                return prior
            interrupted = min(prior.interrupted + int(prior.pending), 3)
            return self._save(
                BootReceipt(
                    pending=True,
                    interrupted=interrupted,
                    safe_mode=force or prior.safe_mode or interrupted == 3,
                )
            )

    def finish(self) -> BootReceipt:
        with self.lock:
            prior = self.load()
            if self.damaged:
                return prior
            return self._save(
                BootReceipt(
                    pending=False,
                    interrupted=prior.interrupted if prior.safe_mode else 0,
                    safe_mode=prior.safe_mode,
                )
            )

    def set_safe_mode(self, enabled: bool) -> BootReceipt:
        with self.lock:
            prior = self.load()
            if self.damaged:
                raise BootReceiptDamaged("Repair the saved boot receipt before changing Safe Mode.")
            return self._save(BootReceipt(pending=prior.pending, safe_mode=enabled))

    def _save(self, receipt: BootReceipt) -> BootReceipt:
        atomic_write(self.path, receipt.model_dump_json())
        return receipt
