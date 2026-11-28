"""Explicit, owner-scoped gallery jobs over the core archive collector."""

import hashlib
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .archive import Archive, ArchiveError, Window
from .civitai_gateway import Page
from .collection import Collection, PeriodFetch
from .gallery_build_archive import build_progress, pause_build, publish_rebuild
from .gallery_build_plan import BuildCommand, BuildSelection, estimate
from .state import atomic_write

MAX_RETAINED = 24
MAX_CONSECUTIVE_FAILURES = 8
Phase = Literal["working", "paused", "failed", "complete"]
Fetch = Callable[[int, str | None, threading.Event], Page]


class BuildScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    owner: Annotated[int, Field(gt=0, le=9_007_199_254_740_991)]
    app: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{2,39}$")]
    approval: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    selection: BuildSelection

    @property
    def key(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    scope: BuildScope
    rebuild: bool
    phase: Phase
    generation: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class BuildBusy(ValueError):
    pass


@dataclass(frozen=True)
class Active:
    receipt: Receipt
    collector: Collection
    windows: tuple[Window, ...]
    authority: object | None


class GalleryBuilder:
    def __init__(
        self,
        root: Path,
        archive: Archive,
        fetch: Fetch,
        reservation: threading.Lock,
        permitted: Callable[[BuildScope], bool],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_retry: Callable[[], None] = lambda: None,
        scope_fetch: Callable[[BuildScope, object | None], PeriodFetch] | None = None,
        authority_epoch: Callable[[], object | None] = lambda: None,
    ) -> None:
        self.root = root / "gallery-build"
        self.archive = archive
        self.fetch = fetch
        self.scope_fetch = scope_fetch
        self.reservation = reservation
        self.permitted = permitted
        self.authority_epoch = authority_epoch
        self.clock = clock
        self.on_retry = on_retry
        self.lock = threading.RLock()
        self.active: Active | None = None

    @property
    def running(self) -> bool:
        with self.lock:
            return self.active is not None

    def suspend(self) -> None:
        with self.lock:
            if self.active is not None:
                self._close(self.active, "paused")

    def _path(self, scope: BuildScope, suffix: str) -> Path:
        if self.root.is_symlink() or self.root.is_junction():
            raise ArchiveError("The gallery build folder is unavailable.")
        result = self.root / (scope.key + suffix)
        if result.is_symlink() or result.is_junction():
            raise ArchiveError("The gallery build checkpoint is unavailable.")
        return result

    def _read(self, scope: BuildScope) -> Receipt | None:
        path = self._path(scope, ".json")
        try:
            with path.open("rb") as stream:
                payload = stream.read(4097)
        except FileNotFoundError:
            return None
        try:
            item = Receipt.model_validate_json(payload) if len(payload) <= 4096 else None
        except ValidationError:
            item = None
        if item is None or item.scope != scope:
            raise ArchiveError("The gallery build checkpoint could not be read.")
        return item

    def _save(self, receipt: Receipt) -> None:
        atomic_write(self._path(receipt.scope, ".json"), receipt.model_dump_json())

    def _work_archive(self, receipt: Receipt | None) -> Archive:
        if receipt and receipt.rebuild and receipt.phase != "complete":
            path = self._stage_path(receipt)
            if self.active and self.active.receipt == receipt:
                return self.active.collector.archive
            if path.is_file():
                return Archive(path)
            raise ArchiveError("The saved rebuild checkpoint is unavailable.")
        return self.archive

    def _stage_path(self, receipt: Receipt) -> Path:
        return self._path(receipt.scope, f"-{receipt.generation}.sqlite")

    def status(self, scope: BuildScope) -> dict[str, object]:
        with self.lock:
            return self._status(scope)

    def _status(self, scope: BuildScope) -> dict[str, object]:
        now = self.clock()
        stamp = int(now.timestamp())
        selection = scope.selection
        windows = selection.windows(now)
        receipt = self._read(scope)
        work = self._work_archive(receipt)
        progress = build_progress(work, windows, selection.ratings, stamp)
        available = (
            build_progress(self.archive, windows, selection.ratings, stamp)
            if work is not self.archive
            else progress
        )
        left = (
            sum(
                build_progress(work, (window,), selection.ratings, stamp).complete
                < len(selection.ratings)
                for window in windows
            )
            if len(windows) > 1
            else int(progress.complete < progress.expected)
        )
        phase = (
            receipt.phase
            if receipt
            else ("complete" if progress.complete == progress.expected else "ready")
        )
        if phase == "working" and (not self.active or self.active.receipt.scope != scope):
            phase = "paused"
        elif phase == "complete" and progress.complete != progress.expected:
            phase = "ready"
        return {
            "selection": selection.model_dump(mode="json"),
            "phase": phase,
            "available": available.complete == available.expected,
            "workingElsewhere": self.active is not None and self.active.receipt.scope != scope,
            "rebuilding": bool(receipt and receipt.rebuild and phase not in ("complete", "ready")),
            "estimate": estimate(selection, left),
            **asdict(progress),
        }

    def command(self, scope: BuildScope, command: BuildCommand) -> dict[str, object]:
        now = self.clock()
        windows = scope.selection.windows(now)
        ratings = scope.selection.ratings
        with self.lock:
            authority = self.authority_epoch()
            if not self.permitted(scope) or self.authority_epoch() is not authority:
                raise BuildBusy("The current account or app cannot collect this gallery.")
            receipt = self._read(scope)
            if command.action == "stop":
                if self.active and self.active.receipt.scope == scope:
                    self._close(self.active, "paused")
                return self._status(scope)
            if self.active:
                if self.active.receipt.scope == scope:
                    return self._status(scope)
                raise BuildBusy(
                    "Another gallery build is running. Stop it before starting a new one."
                )
            rebuild = command.action == "rebuild"
            retained = receipt and receipt.phase != "complete"
            if command.action == "continue":
                if not retained or receipt is None:
                    raise BuildBusy("There is no saved build to continue.")
                rebuild = receipt.rebuild
            elif retained and receipt is not None and (receipt.rebuild or rebuild):
                raise BuildBusy("Continue the saved rebuild to keep its checkpoint.")
            if rebuild:
                if command.action == "rebuild" and command.confirmation != scope.selection.day:
                    raise BuildBusy("Confirm the archive date before rebuilding it.")
                original = build_progress(self.archive, windows, ratings, int(now.timestamp()))
                if original.complete != original.expected:
                    raise BuildBusy("Build this period before rebuilding it.")
            else:
                current = build_progress(self.archive, windows, ratings, int(now.timestamp()))
                if current.complete == current.expected:
                    return self._status(scope)

            path = self._path(scope, ".json")
            if not path.exists() and sum(1 for _ in self.root.glob("*.json")) >= MAX_RETAINED:
                raise BuildBusy(
                    "Too many saved gallery jobs are waiting. Finish a saved job first."
                )
            live = Receipt(
                scope=scope,
                rebuild=rebuild,
                phase="working",
                generation=receipt.generation if retained and receipt is not None else uuid4().hex,
            )
            work = self.archive
            if rebuild:
                work = self._work_archive(receipt) if retained else Archive(self._stage_path(live))
            self._save(live)
            work.queue(windows, explicit=True, ratings=ratings)
            self.active = Active(
                live,
                Collection(
                    work,
                    self.fetch,
                    period_fetch=self.scope_fetch(scope, authority) if self.scope_fetch else None,
                    peer_archive=self.archive,
                    clock=self.clock,
                    ratings=lambda: ratings,
                    on_retry=self.on_retry,
                ),
                windows,
                authority,
            )
            return self._status(scope)

    def _close(self, active: Active, phase: Phase) -> None:
        active.collector.cancel.set()
        self.active = None
        scope = active.receipt.scope
        if phase != "complete":
            pause_build(active.collector.archive, active.windows, scope.selection.ratings)
        self._save(active.receipt.model_copy(update={"phase": phase}))
        if phase == "complete":
            if active.receipt.rebuild:
                self._stage_path(active.receipt).unlink(missing_ok=True)
            self._path(scope, ".json").unlink(missing_ok=True)

    def tick(self) -> int:
        if not self.reservation.acquire(blocking=False):
            return 0
        try:
            with self.lock:
                active = self.active
            if active is None:
                return 0

            def allowed() -> bool:
                # Never take the builder lock from an archive write. Stop may hold
                # it while waiting to pause those receipts. The event retires the write.
                return (
                    not active.collector.cancel.is_set()
                    and self.active is active
                    and self.authority_epoch() is active.authority
                    and self.permitted(active.receipt.scope)
                    and self.authority_epoch() is active.authority
                )

            performed = active.collector.tick(
                pages=1,
                windows=active.windows,
                allowed=allowed,
                review_commit=True,
                stop_on_terminal=True,
            )
            with self.lock:
                if self.active is not active:
                    return performed
                if not allowed():
                    self._close(active, "paused")
                    return performed
                scope = active.receipt.scope
                current = build_progress(
                    active.collector.archive,
                    active.windows,
                    scope.selection.ratings,
                    int(self.clock().timestamp()),
                )
                if current.complete == current.expected:
                    if active.receipt.rebuild:
                        try:
                            publish_rebuild(
                                self.archive,
                                active.collector.archive,
                                active.windows,
                                scope.selection.ratings,
                                allowed=allowed,
                            )
                        except ArchiveError:
                            self._close(active, "failed")
                            return performed
                    self._close(active, "complete")
                elif current.paused or current.attempts >= MAX_CONSECUTIVE_FAILURES:
                    self._close(active, "failed")
            return performed
        finally:
            self.reservation.release()
