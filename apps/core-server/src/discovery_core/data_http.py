"""Authenticated data-management routes. Identifiers are validated, not treated as paths."""

import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .archive import ALL_RATINGS, Archive, ArchiveError, Feed, Window
from .capture_schedule import capture_slots, stored_seed
from .civitai_gateway import ListingGateway, Page
from .collection import Collection, PeriodFetch
from .diagnostics import Diagnostics, Event
from .gallery_build import BuildScope, GalleryBuilder
from .legacy_migration import LegacyMigration
from .snapshots import RestoreUnavailable, Snapshots
from .social_gateway import SocialError
from .state import CapturePreferences, CaptureUpdate, SettingsConflict, SettingsStore

COLLECTION_RATINGS = {"safe": ALL_RATINGS[:2], "mature": ALL_RATINGS[:3], "all": ALL_RATINGS}


class DataAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["refresh", "pause", "backup", "restore", "delete-backup", "retention-preview"]
    day: str | None = Field(default=None, max_length=10)
    name: str | None = Field(default=None, max_length=60)
    confirmation: str | None = Field(default=None, max_length=60)


class DataServices:
    def __init__(
        self,
        root: Path,
        settings: SettingsStore,
        credential: Callable[[], tuple[int, str] | None],
        fetch: Callable[[int, str | None, threading.Event], Page] | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        legacy_archive: Path | None = None,
    ):
        self.archive = Archive(root / "archive.sqlite")
        self.snapshots = Snapshots(self.archive, root / "backups")
        self.settings = settings
        self.credential = credential
        self.authority_epoch: Callable[[], object | None] = lambda: None
        self.clock = clock
        self.diagnostics: Diagnostics | None = None
        try:
            self.capture_seed: int | None = stored_seed(root / "capture-schedule.seed")
        except OSError, ValueError:
            self.capture_seed = None
        self.gateway = ListingGateway(credential)
        self.fetch_override = fetch
        self.collection = Collection(
            self.archive,
            fetch or self.gateway.fetch,
            period_fetch=self.gateway.fetch_period if fetch is None else None,
            clock=clock,
            ratings=self.collection_ratings,
            on_retry=lambda: self.capture_event("capture_retry_wait"),
        )
        self.wake = threading.Event()
        self.shutdown = threading.Event()
        self.worker: threading.Thread | None = None
        self.worker_backoff = threading.Event()
        self.module_tick: Callable[[int], object] | None = None
        self.catalog_tick: Callable[[], object] | None = None
        self.package_tick: Callable[[int], object] | None = None
        self.idle_tick: Callable[[], None] | None = None
        self.auxiliary_faults: dict[Event, tuple[int, float]] = {}
        self.manual_lock = threading.Lock()
        self.manual_windows: tuple[Window, ...] = ()
        self.gallery_builder: GalleryBuilder | None = None
        self.legacy_migration = (
            LegacyMigration(legacy_archive, self.archive, self.collection.active)
            if legacy_archive is not None
            else None
        )

    def configure_gallery_builder(self, approved: Callable[[BuildScope], bool]) -> None:
        def permitted(scope: BuildScope) -> bool:
            grant = self.credential()
            return grant is not None and grant[0] == scope.owner and approved(scope)

        def scope_fetch(scope: BuildScope, authority: object | None) -> PeriodFetch:
            def fetch(feed: Feed, cancel: threading.Event) -> Page:
                return self.gateway.fetch_period(
                    feed,
                    cancel,
                    expected_owner=scope.owner,
                    allowed=lambda: self.authority_epoch() is authority and permitted(scope),
                )

            return fetch

        self.gallery_builder = GalleryBuilder(
            self.archive.path.parent,
            self.archive,
            self.collection.fetch,
            self.collection.active,
            permitted,
            clock=self.clock,
            on_retry=lambda: self.capture_event("capture_retry_wait"),
            scope_fetch=scope_fetch if self.fetch_override is None else None,
            authority_epoch=lambda: self.authority_epoch(),
        )

    def collection_ratings(self) -> tuple[int, ...]:
        return COLLECTION_RATINGS[self.settings.read().core.collection_coverage]

    def capture_event(self, code: Event) -> None:
        if self.diagnostics is not None:
            try:
                self.diagnostics.append(code)
            except Exception:
                # A failed diagnostic write cannot invalidate the completed local command.
                return

    def overview(self) -> dict[str, object]:
        return {
            **self.archive.overview(ratings=self.collection_ratings()),
            "backups": self.snapshots.names(),
            "collectionActive": self.collection.active.locked()
            or (self.gallery_builder is not None and self.gallery_builder.running),
            "retentionPolicy": "unlimited",
        }

    def capture_status(self) -> dict[str, object]:
        now = int(self.clock().timestamp())
        saved = self.settings.read()
        preferences = CapturePreferences.from_core(saved.core)
        progress = self.archive.collection_progress(now, COLLECTION_RATINGS[preferences.coverage])
        next_run = None
        paused = self.collection.cancel.is_set()
        last = self.archive.last_trigger()
        thread = self.worker
        worker_state = (
            "not-started"
            if thread is None
            else "stopped"
            if not thread.is_alive()
            else "recovering"
            if self.worker_backoff.is_set()
            else "running"
        )
        if (
            preferences.enabled
            and not paused
            and self.capture_seed is not None
            and worker_state != "stopped"
        ):
            previous, scheduled = capture_slots(
                now, preferences.hours, preferences.minute, self.capture_seed
            )
            retry = progress["retryAt"]
            next_run = now if last is None or previous > last else scheduled
            if isinstance(retry, int):
                next_run = min(next_run, retry)
        return {
            "available": True,
            "revision": saved.revision,
            "values": preferences.model_dump(),
            "nextRunAt": next_run,
            "lastScheduledAt": last,
            "active": self.collection.active.locked(),
            "sessionPaused": paused,
            "scheduleAvailable": self.capture_seed is not None,
            "workerState": worker_state,
            **progress,
        }

    def update_capture(self, update: CaptureUpdate) -> dict[str, object]:
        self.settings.update_capture(update)
        self.wake.set()
        return self.capture_status()

    def perform(
        self,
        action: DataAction,
        *,
        manual_worker: bool,
        owner: int | None = None,
        allowed: Callable[[], bool] = lambda: True,
    ) -> dict[str, object]:
        from datetime import date

        if (
            action.action in ("refresh", "restore")
            and self.legacy_migration is not None
            and self.legacy_migration.running
        ):
            raise ValueError("Finish the local archive import before collecting or restoring data.")
        if action.action == "refresh":
            if not manual_worker and self.worker is not None and not self.worker.is_alive():
                raise ValueError("Restart Discovery before requesting collection.")
            if self.gallery_builder is not None and self.gallery_builder.running:
                raise ValueError(
                    "Stop the selected gallery build before starting another collection."
                )
            day = date.fromisoformat(action.day) if action.day is not None else None
            targets = self.collection.windows(day)
            added = self.collection.trigger(
                day=day,
                interval=self.settings.read().core.collection_hours,
                manual=True,
                targets=targets,
            )
            with self.manual_lock:
                self.manual_windows = targets
            self.capture_event("capture_requested")
            if manual_worker:
                self.collection.tick(windows=targets)
            else:
                self.wake.set()
            return {"queued": added}
        if action.action == "pause":
            if self.gallery_builder is not None:
                self.gallery_builder.suspend()
            with self.manual_lock:
                self.manual_windows = ()
            return {"paused": self.collection.pause()}
        if action.action == "backup":
            return {"backup": self.snapshots.create(owner)}
        if action.action == "delete-backup":
            if not action.name or not action.confirmation:
                raise ValueError("Confirm the snapshot name to delete.")
            self.snapshots.remove(action.name, action.confirmation)
            return {"deleted": True}
        if action.action == "restore":
            if not action.name or not action.confirmation:
                raise ValueError("Confirm the snapshot name to restore.")
            if self.gallery_builder is not None and self.gallery_builder.running:
                raise ValueError("Stop the selected gallery build before restoring a backup.")
            if not self.collection.active.acquire(blocking=False):
                raise ValueError("Pause collection before restoring a backup.")
            try:
                self.snapshots.restore(action.name, action.confirmation, owner, allowed=allowed)
            finally:
                self.collection.active.release()
            return {"restored": True}
        if not action.day:
            raise ValueError("Choose a date for the retention preview.")
        return {"matched": self.archive.retention_preview(date.fromisoformat(action.day))}

    @contextmanager
    def running(self) -> Iterator[None]:
        thread = threading.Thread(target=self._loop, daemon=True, name="discovery-collection")
        self.worker = thread
        thread.start()
        try:
            yield
        finally:
            self.shutdown.set()
            self.collection.cancel.set()
            if self.gallery_builder is not None:
                try:
                    self.gallery_builder.suspend()
                except ArchiveError, sqlite3.Error, OSError:
                    # The worker is still canceled. A previously committed cursor is safe to resume.
                    pass
            self.wake.set()
            thread.join(timeout=30)
            if thread.is_alive():
                raise RuntimeError("The local collection worker did not stop cleanly.")
            if self.legacy_migration is not None:
                self.legacy_migration.finish()

    def _loop(self) -> None:
        faults = 0
        while not self.shutdown.is_set():
            try:
                now = int(self.clock().timestamp())
                if self.module_tick is not None:
                    self._auxiliary("module_job_worker_fault", self.module_tick, now)
                if self.catalog_tick is not None:
                    self._auxiliary("module_catalog_worker_fault", self.catalog_tick)
                if self.package_tick is not None:
                    self._auxiliary("module_update_worker_fault", self.package_tick, now)
                activity = 0
                try:
                    activity = self.capture_step(now)
                    if (
                        not activity
                        and self.idle_tick is not None
                        and not self.collection.active.locked()
                    ):
                        self._auxiliary("module_idle_worker_fault", self.idle_tick)
                except ArchiveError, sqlite3.Error, ValueError, OSError, SocialError:
                    # Known failures retry from durable state.
                    pass
                faults = 0
                if not activity:
                    delay = min(
                        (
                            until - time.monotonic()
                            for event, (_, until) in self.auxiliary_faults.items()
                            if event != "module_idle_worker_fault"
                            or not self.collection.active.locked()
                        ),
                        default=5.0,
                    )
                    self.wake.wait(min(5.0, max(0.05, delay)))
                    self.wake.clear()
                continue
            except Exception:
                # The scheduler is a last-resort exception boundary. Never persist
                # the exception or provider data, and do not catch process-exit signals.
                faults = min(faults + 1, 5)
                self.worker_backoff.set()
                try:
                    if faults == 1:
                        self.capture_event("capture_worker_fault")
                    self.shutdown.wait(min(30, 2**faults))
                finally:
                    self.worker_backoff.clear()

    def _auxiliary[**Args](
        self,
        event: Event,
        operation: Callable[Args, object],
        *args: Args.args,
        **kwargs: Args.kwargs,
    ) -> None:
        failures, until = self.auxiliary_faults.get(event, (0, 0.0))
        if time.monotonic() < until:
            return
        try:
            operation(*args, **kwargs)
        except Exception:
            failures = min(failures + 1, 5)
            self.auxiliary_faults[event] = (failures, time.monotonic() + min(30, 2**failures))
            if failures == 1:
                self.capture_event(event)
        else:
            self.auxiliary_faults.pop(event, None)

    def capture_step(self, now: int) -> int:
        if self.legacy_migration is not None and self.legacy_migration.running:
            return 0
        if self.gallery_builder is not None and self.gallery_builder.running:
            return self.gallery_builder.tick()
        if self.collection.cancel.is_set():
            return 0
        settings = self.settings.read().core
        automatic = settings.collection_auto and self.capture_seed is not None
        slot = None
        if automatic and self.capture_seed is not None:
            last = self.archive.last_trigger()
            previous, _ = capture_slots(
                now, settings.collection_hours, settings.collection_minute, self.capture_seed
            )
            if last is None or previous > last:
                slot = previous
        with self.manual_lock:
            manual = self.manual_windows
        manual_due = self.archive.due(now, ratings=self.collection_ratings(), windows=manual)
        windows = manual if manual_due is not None or not automatic else None
        if (
            slot is None
            and self.archive.due(now, ratings=self.collection_ratings(), windows=windows) is None
        ):
            return 0
        epoch = self.authority_epoch()
        grant = self.credential()
        if grant is None or self.authority_epoch() is not epoch:
            return 0
        owner = grant[0]
        if slot is not None:
            self.collection.trigger(interval=settings.collection_hours, slot=slot)
            self.capture_event("capture_scheduled")

        def still_enabled() -> bool:
            if self.authority_epoch() is not epoch:
                return False
            current = self.credential()
            if current is None or current[0] != owner or self.authority_epoch() is not epoch:
                return False
            if windows is None:
                return self.settings.read().core.collection_auto
            with self.manual_lock:
                return bool(windows) and self.manual_windows == windows

        def scoped_period(feed: Feed, cancel: threading.Event) -> Page:
            return self.gateway.fetch_period(
                feed, cancel, expected_owner=owner, allowed=still_enabled
            )

        return self.collection.tick(
            windows=windows,
            allowed=still_enabled,
            review_commit=True,
            scoped_period=scoped_period
            if self.collection.period_fetch == self.gateway.fetch_period
            else None,
        )


def register_data(
    app: FastAPI,
    services: DataServices,
    bounded_json: Callable[[Request], Awaitable[bytes]],
    *,
    manual_worker: bool = False,
    diagnostics: Diagnostics | None = None,
    current_owner: Callable[[Request], int | None] | None = None,
) -> None:
    services.diagnostics = diagnostics

    @app.get("/api/data")
    def overview() -> dict[str, object]:
        try:
            return services.overview()
        except ArchiveError, sqlite3.Error:
            raise HTTPException(status_code=503, detail="Local archive is unavailable.") from None

    @app.get("/api/capture")
    def capture_status() -> dict[str, object]:
        try:
            return services.capture_status()
        except ArchiveError, sqlite3.Error, OSError, ValueError:
            raise HTTPException(status_code=503, detail="Capture status is unavailable.") from None

    @app.put("/api/capture")
    async def capture_settings(request: Request) -> dict[str, object]:
        try:
            update = CaptureUpdate.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(status_code=422, detail="Choose valid capture settings.") from None
        try:
            state = await run_in_threadpool(services.update_capture, update)
            await run_in_threadpool(services.capture_event, "settings_saved")
            return state
        except SettingsConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except ArchiveError, sqlite3.Error, OSError, ValueError:
            raise HTTPException(
                status_code=503, detail="Could not save the capture settings."
            ) from None

    @app.put("/api/data")
    async def action(request: Request) -> dict[str, object]:
        try:
            update = DataAction.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(status_code=422, detail="Provide a valid data action.") from None
        owner = request.state.discovery_viewer.owner_id

        def allowed() -> bool:
            return current_owner is None or (owner is not None and current_owner(request) == owner)

        try:
            return await run_in_threadpool(
                services.perform,
                update,
                manual_worker=manual_worker,
                owner=owner,
                allowed=allowed,
            )
        except RestoreUnavailable:
            raise HTTPException(
                status_code=503,
                detail="Could not finish restoring this backup. Check local storage and review the current archive before retrying.",
            ) from None
        except ValueError, ArchiveError:
            raise HTTPException(
                status_code=409,
                detail="The data action could not be completed. Check the date, backup confirmation or collection status.",
            ) from None
        except sqlite3.Error, OSError:
            raise HTTPException(status_code=503, detail="Local storage is unavailable.") from None
