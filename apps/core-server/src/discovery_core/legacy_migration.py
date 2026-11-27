"""Owner-bound preview and explicit local migration job. No client file paths."""

import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .archive import Archive, ArchiveError
from .legacy_archive import (
    LegacyResult,
    MigrationCanceled,
    import_history,
    legacy_preview,
    migrate_legacy,
)
from .legacy_archive_source import LegacyPlan, LegacySourceError


class LegacyCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    action: Literal["preview", "migrate", "cancel"]
    ticket: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None
    confirmed: bool = False


class LegacyConflict(ValueError):
    pass


@dataclass(frozen=True)
class Prepared:
    owner: int
    ticket: str
    expires: float
    plan: LegacyPlan


Phase = Literal["idle", "preview", "running", "stopping", "canceled", "complete", "error"]


class LegacyMigration:
    def __init__(self, source: Path, target: Archive, reservation: threading.Lock) -> None:
        self.source = source
        self.target = target
        self.reservation = reservation
        self.lock = threading.RLock()
        self.phase: Phase = "idle"
        self.preview: Prepared | None = None
        self.worker: threading.Thread | None = None
        self.stop = threading.Event()
        self.rows = 0
        self.result: LegacyResult | None = None
        self.message: str | None = None

    @property
    def running(self) -> bool:
        with self.lock:
            return self.phase in ("running", "stopping")

    def status(self, owner: int) -> dict[str, object]:
        with self.lock:
            prepared = self.preview
            if prepared is None or prepared.owner != owner:
                return {"available": True, "phase": "idle", "busy": self.running}
            return {
                "available": True,
                "phase": self.phase,
                "busy": self.running,
                "plan": prepared.plan.projection(),
                "ticket": prepared.ticket,
                "rows": self.rows,
                "result": self.result.projection() if self.result else None,
                "message": self.message,
            }

    def command(
        self, owner: int, command: LegacyCommand, allowed: Callable[[], bool]
    ) -> dict[str, object]:
        with self.lock:
            if not allowed():
                raise LegacyConflict("Your local session changed. Reopen Storage to continue.")
            if command.action == "preview":
                if self.running:
                    raise LegacyConflict("An archive import is already in progress.")
                plan = legacy_preview(self.source, self.target)
                if not allowed():
                    raise LegacyConflict("Your local session changed before the preview completed.")
                self.preview = Prepared(owner, secrets.token_hex(16), time.monotonic() + 900, plan)
                self.result = import_history(self.target, plan.fingerprint)
                self.rows = 0
                self.phase = "complete" if self.result else "preview"
                self.message = None
                return self.status(owner)
            prepared = self.preview
            if (
                prepared is None
                or prepared.owner != owner
                or not command.ticket
                or not secrets.compare_digest(command.ticket, prepared.ticket)
            ):
                raise LegacyConflict("Prepare this archive again before making changes.")
            if command.action == "cancel":
                if self.phase == "running":
                    self.phase = "stopping"
                    self.stop.set()
                return self.status(owner)
            if not command.confirmed or time.monotonic() >= prepared.expires:
                raise LegacyConflict("Confirm a current import preview before making changes.")
            if self.running:
                return self.status(owner)
            self.stop = threading.Event()
            self.rows = 0
            self.phase = "running"
            self.result = None
            self.message = None
            self.worker = threading.Thread(
                target=self._run,
                args=(prepared, self.stop, allowed),
                daemon=True,
                name="legacy-import-worker",
            )
            try:
                self.worker.start()
            except RuntimeError:
                self.phase = "error"
                self.message = "The archive import could not start. Try again."
            return self.status(owner)

    def _run(self, prepared: Prepared, stop: threading.Event, allowed: Callable[[], bool]) -> None:
        def progress(rows: int) -> None:
            with self.lock:
                self.rows = rows

        phase: Phase = "error"
        message: str | None = (
            "The selected archive could not be imported. Your saved data was not replaced."
        )
        result = None
        reserved = False
        try:
            deadline = time.monotonic() + 12
            while not stop.is_set() and allowed() and time.monotonic() < deadline:
                if self.reservation.acquire(timeout=0.15):
                    reserved = True
                    break
            if stop.is_set() or not allowed():
                raise MigrationCanceled("The import stopped before publishing changes.")
            if not reserved:
                raise LegacySourceError("Storage is busy collecting. Pause collection and retry.")
            result = migrate_legacy(
                self.source, self.target, prepared.plan, stop, allowed, progress
            )
            phase, message = "complete", None
        except MigrationCanceled:
            phase = "canceled"
            message = "Import stopped. Your archive was not changed."
        except LegacySourceError as error:
            phase = "error"
            message = str(error)
        except ArchiveError, sqlite3.Error, OSError:
            phase = "error"
            message = (
                "The selected archive could not be imported. Your saved data was not replaced."
            )
        finally:
            if reserved:
                self.reservation.release()
            with self.lock:
                self.phase = phase
                self.result = result
                self.message = message

    def finish(self) -> None:
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker is not None and worker.ident is not None:
            worker.join(20)
            if worker.is_alive():
                raise RuntimeError("The staged archive import did not stop cleanly.")
