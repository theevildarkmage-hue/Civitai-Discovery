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
    collection_hours: Literal[12, 24] = 24
    collection_coverage: Literal["safe", "mature", "all"] = "all"
    detail_video_sound: bool = True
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


class CoreSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: Annotated[int, Field(ge=0)]
    values: CorePreferences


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
            return SettingsDocument.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return SettingsDocument()

    def update_core(self, update: CoreSettingsUpdate) -> SettingsDocument:
        with self.lock:
            settings = self._check_revision(update.revision)
            return self._save(settings.model_copy(update={"core": update.values}))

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

    def remove_module(self, module: str) -> None:
        with self.lock:
            settings = self._read()
            if module in settings.modules:
                values = {key: value for key, value in settings.modules.items() if key != module}
                self._save(settings.model_copy(update={"modules": values}))

    def _save(self, settings: SettingsDocument) -> SettingsDocument:
        saved = settings.model_copy(update={"revision": settings.revision + 1})
        atomic_write(self.path, saved.model_dump_json())
        return saved


class BootReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    pending: bool = False
    interrupted: Annotated[int, Field(ge=0, le=3)] = 0
    safe_mode: bool = False


class Recovery:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()

    def load(self) -> BootReceipt:
        try:
            return BootReceipt.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return BootReceipt()

    def begin(self, *, force: bool = False) -> BootReceipt:
        with self.lock:
            prior = self.load()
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
            return self._save(BootReceipt(pending=prior.pending, safe_mode=enabled))

    def _save(self, receipt: BootReceipt) -> BootReceipt:
        atomic_write(self.path, receipt.model_dump_json())
        return receipt
