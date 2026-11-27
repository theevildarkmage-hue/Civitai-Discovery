"""Read the v3 profile's proven owner-bound viewing encounters without writing its files."""

import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .gallery_seen import SeenStore
from .legacy_archive_source import LegacySourceError, _table_columns, open_legacy

MAX_ENCOUNTERS = 250_000
MAX_SCAN_SECONDS = 30


@dataclass(frozen=True)
class SeenImportPlan:
    fingerprint: str
    owner: int
    accepted: int
    unreliable: int

    def projection(self) -> dict[str, int]:
        return {"creatorDays": self.accepted, "unreliableRows": self.unreliable}


def _owner(db: sqlite3.Connection, owner: int) -> None:
    if not 0 < owner <= 2**53 - 1 or not {"key", "value"}.issubset(
        _table_columns(db, "sync_state")
    ):
        raise LegacySourceError("This v3 viewing history has no verifiable owner.")
    values = db.execute("SELECT value FROM sync_state WHERE key='account_id' LIMIT 2").fetchall()
    if len(values) != 1 or type(values[0][0]) not in (str, int) or str(values[0][0]) != str(owner):
        raise LegacySourceError("The v3 viewing history does not match this Civitai account.")


def legacy_account_binding(source: Path, owner: int) -> None:
    with open_legacy(source) as (db, _):
        _owner(db, owner)


def _rows(db: sqlite3.Connection, deadline: float) -> Iterator[tuple[date, str] | None]:
    columns = _table_columns(db, "seen_creators")
    if not {"day", "username_key"}.issubset(columns):
        raise LegacySourceError("This is not a supported v3 viewing history.")
    statement = (
        "SELECT day,username_key,tracking_version FROM seen_creators LIMIT ?"
        if "tracking_version" in columns
        else "SELECT day,username_key,1 FROM seen_creators LIMIT ?"
    )
    for index, (day, name, version) in enumerate(db.execute(statement, (MAX_ENCOUNTERS + 1,))):
        if index >= MAX_ENCOUNTERS or time.monotonic() >= deadline:
            raise LegacySourceError("The v3 viewing history exceeds the safe import limit.")
        if (
            version != 2
            or not isinstance(day, str)
            or len(day) != 10
            or not isinstance(name, str)
            or not 0 < len(name) <= 200
            or not name.isprintable()
        ):
            yield None
            continue
        try:
            normalized = date.fromisoformat(day)
        except ValueError:
            yield None
            continue
        if normalized.isoformat() != day:
            yield None
            continue
        yield normalized, name.casefold()


def preview_seen(source: Path, owner: int) -> SeenImportPlan:
    with open_legacy(source) as (db, fingerprint):
        _owner(db, owner)
        accepted = unreliable = 0
        for row in _rows(db, time.monotonic() + MAX_SCAN_SECONDS):
            if row is None:
                unreliable += 1
            else:
                accepted += 1
        return SeenImportPlan(fingerprint, owner, accepted, unreliable)


def import_seen(
    source: Path,
    target: SeenStore,
    owner: int,
    plan: SeenImportPlan,
    authorized: Callable[[], bool],
) -> int:
    if plan.owner != owner or not authorized() or source.resolve() == target.path.resolve():
        raise LegacySourceError("The viewing history import is not authorized.")
    with open_legacy(source) as (db, fingerprint):
        if fingerprint != plan.fingerprint:
            raise LegacySourceError("The v3 viewing history changed. Prepare a new preview.")
        _owner(db, owner)
        return target.merge_legacy_creators(
            owner,
            (row for row in _rows(db, time.monotonic() + MAX_SCAN_SECONDS) if row is not None),
            authorized,
        )


class SeenCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["preview", "merge"]
    ticket: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None


@dataclass(frozen=True)
class PreparedSeen:
    plan: SeenImportPlan
    ticket: str
    expires: float
    imported: int | None = None


class LegacySeenTransfer:
    def __init__(self, source: Path, target: SeenStore) -> None:
        self.source = source
        self.target = target
        self.lock = threading.RLock()
        self.pending: PreparedSeen | None = None

    def status(self, owner: int) -> dict[str, object]:
        with self.lock:
            pending = self.pending
            if (
                pending is None
                or pending.plan.owner != owner
                or pending.expires <= time.monotonic()
            ):
                return {"available": True, "phase": "idle"}
            return {
                "available": True,
                "phase": "complete" if pending.imported is not None else "preview",
                "counts": pending.plan.projection(),
                "ticket": pending.ticket,
                "imported": pending.imported,
            }

    def execute(
        self, owner: int, command: SeenCommand, allowed: Callable[[], bool]
    ) -> dict[str, object]:
        with self.lock:
            if not allowed():
                raise LegacySourceError("Import is not authorized for this session.")
            if command.action == "preview" and command.ticket is None:
                self.pending = None
                plan = preview_seen(self.source, owner)
                if not allowed():
                    raise LegacySourceError("Import is not authorized for this session.")
                self.pending = PreparedSeen(plan, secrets.token_hex(16), time.monotonic() + 600)
            else:
                pending = self.pending
                if (
                    command.action != "merge"
                    or pending is None
                    or pending.plan.owner != owner
                    or pending.expires <= time.monotonic()
                    or command.ticket is None
                    or not secrets.compare_digest(pending.ticket, command.ticket)
                ):
                    raise LegacySourceError(
                        "Prepare the viewing history preview again before importing."
                    )
                if pending.imported is None:
                    imported = import_seen(self.source, self.target, owner, pending.plan, allowed)
                    self.pending = PreparedSeen(
                        pending.plan, pending.ticket, pending.expires, imported
                    )
            return self.status(owner)
