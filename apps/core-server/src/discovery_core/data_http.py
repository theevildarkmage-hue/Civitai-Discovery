"""Authenticated data-management routes. Identifiers are validated, not treated as paths."""

import sqlite3
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .archive import ALL_RATINGS, Archive, ArchiveError
from .civitai_gateway import ListingGateway, Page
from .collection import Collection
from .snapshots import Snapshots
from .social_gateway import SocialError
from .state import SettingsStore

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
    ):
        self.archive = Archive(root / "archive.sqlite")
        self.snapshots = Snapshots(self.archive, root / "backups")
        self.settings = settings
        self.credential = credential
        self.gateway = ListingGateway(credential)
        self.collection = Collection(
            self.archive, fetch or self.gateway.fetch, ratings=self.collection_ratings
        )
        self.wake = threading.Event()
        self.shutdown = threading.Event()
        self.module_tick: Callable[[int], object] | None = None
        self.idle_tick: Callable[[], None] | None = None

    def collection_ratings(self) -> tuple[int, ...]:
        return COLLECTION_RATINGS[self.settings.read().core.collection_coverage]

    def overview(self) -> dict[str, object]:
        return {
            **self.archive.overview(ratings=self.collection_ratings()),
            "backups": self.snapshots.names(),
            "collectionActive": self.collection.active.locked(),
            "retentionPolicy": "unlimited",
        }

    def perform(self, action: DataAction, *, manual_worker: bool) -> dict[str, object]:
        from datetime import date

        if action.action == "refresh":
            day = date.fromisoformat(action.day) if action.day is not None else None
            added = self.collection.trigger(
                day=day,
                interval=self.settings.read().core.collection_hours,
                manual=True,
            )
            if manual_worker:
                self.collection.tick()
            else:
                self.wake.set()
            return {"queued": added}
        if action.action == "pause":
            return {"paused": self.collection.pause()}
        if action.action == "backup":
            return {"backup": self.snapshots.create()}
        if action.action == "delete-backup":
            if not action.name or not action.confirmation:
                raise ValueError("Confirm the snapshot name to delete.")
            self.snapshots.remove(action.name, action.confirmation)
            return {"deleted": True}
        if action.action == "restore":
            if not action.name or not action.confirmation:
                raise ValueError("Confirm the snapshot name to restore.")
            if not self.collection.active.acquire(blocking=False):
                raise ValueError("Pause collection before restoring a backup.")
            try:
                self.snapshots.restore(action.name, action.confirmation)
            finally:
                self.collection.active.release()
            return {"restored": True}
        if not action.day:
            raise ValueError("Choose a date for the retention preview.")
        return {"matched": self.archive.retention_preview(date.fromisoformat(action.day))}

    @contextmanager
    def running(self) -> Iterator[None]:
        thread = threading.Thread(target=self._loop, daemon=True, name="discovery-collection")
        thread.start()
        try:
            yield
        finally:
            self.shutdown.set()
            self.collection.cancel.set()
            self.wake.set()
            thread.join(timeout=30)
            if thread.is_alive():
                raise RuntimeError("The local collection worker did not stop cleanly.")

    def _loop(self) -> None:
        while not self.shutdown.is_set():
            now = int(datetime.now(UTC).timestamp())
            if self.module_tick is not None:
                try:
                    self.module_tick(now)
                except ArchiveError, sqlite3.Error, ValueError, OSError:
                    # A module receipt failure must not interrupt core collection.
                    pass
            try:
                interval = self.settings.read().core.collection_hours
                needs_work = (
                    self.archive.scheduled(now, interval)
                    or self.archive.due(now, ratings=self.collection_ratings()) is not None
                )
                if (
                    needs_work
                    and not self.collection.cancel.is_set()
                    and self.credential() is not None
                ):
                    self.collection.trigger(interval=interval)
                    performed = self.collection.tick()
                    if performed:
                        continue
                if self.idle_tick is not None and not self.collection.active.locked():
                    self.idle_tick()
            except ArchiveError, sqlite3.Error, ValueError, OSError, SocialError:
                # Checks are retried from durable state. No provider body or user data is logged.
                pass
            self.wake.wait(5)
            self.wake.clear()


def register_data(
    app: FastAPI,
    services: DataServices,
    bounded_json: Callable[[Request], Awaitable[bytes]],
    *,
    manual_worker: bool = False,
) -> None:
    @app.get("/api/data")
    def overview() -> dict[str, object]:
        try:
            return services.overview()
        except ArchiveError, sqlite3.Error:
            raise HTTPException(status_code=503, detail="Local archive is unavailable.") from None

    @app.put("/api/data")
    async def action(request: Request) -> dict[str, object]:
        try:
            update = DataAction.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(status_code=422, detail="Provide a valid data action.") from None
        try:
            return await run_in_threadpool(services.perform, update, manual_worker=manual_worker)
        except ValueError, ArchiveError:
            raise HTTPException(
                status_code=409,
                detail="The data action could not be completed. Check the date, backup confirmation or collection status.",
            ) from None
        except sqlite3.Error, OSError:
            raise HTTPException(status_code=503, detail="Local storage is unavailable.") from None
