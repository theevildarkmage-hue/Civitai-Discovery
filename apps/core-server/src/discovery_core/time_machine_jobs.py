"""Bounded Time Machine preparation sharing Discovery's existing provider lanes."""

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from .archive import CoverageError
from .civitai_gateway import GatewayError, ListingGateway, bounded_int, bounded_text
from .content_mirror import ContentMirror
from .content_policy import ArtworkTags, Audience, ContentShape, normalize_artwork_tags
from .media_availability import MissingArtwork
from .social_gateway import SocialError, SocialGateway
from .time_machine import HistoryConflict, HistoryCursor, TimeMachine

PRIME_BATCH = 24
Scope = tuple[int, str]


class TimeMachineJobs:
    def __init__(
        self,
        store: TimeMachine,
        social: SocialGateway,
        listing: ListingGateway,
        content: ContentMirror | None = None,
    ):
        self.store = store
        self.social = social
        self.listing = listing
        self.content = content
        self.lock = threading.Lock()
        self.shutdown = False
        self.worker: threading.Thread | None = None
        self.job_cancel: threading.Event | None = None
        self.active: Scope | None = None
        self.failed: Scope | None = None
        self.stopped: Scope | None = None
        self.retry_at = 0.0

    def status(self, owner: int, app: str) -> dict[str, bool]:
        with self.lock:
            scope = (owner, app)
            running = self.active == scope
            return {
                "running": running,
                "stopping": running and self.stopped == scope,
                "stopped": self.stopped == scope and not running,
                "failed": self.failed == scope,
            }

    def stop(self, owner: int, app: str) -> None:
        with self.lock:
            if self.active == (owner, app):
                self._stop_job()

    def stop_for_owner(self, owner: int) -> None:
        """The trusted profile reset retires active imports without deleting the walk."""
        with self.lock:
            if self.active is not None and self.active[0] == owner:
                self._stop_job()

    def _stop_job(self) -> None:
        if self.job_cancel is not None:
            self.stopped = self.active
            self.job_cancel.set()

    def begin(
        self,
        owner: int,
        app: str,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        allowed: Callable[[], bool],
        selected: int | None = None,
        missing: frozenset[MissingArtwork] = frozenset(),
    ) -> None:
        with self.lock:
            if self.shutdown or self.active is not None or time.monotonic() < self.retry_at:
                return
            scope = (owner, app)
            cancel = threading.Event()
            self.active, self.failed, self.stopped = scope, None, None
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._work,
                args=(
                    scope,
                    followed,
                    tuple(ratings),
                    audience,
                    allowed,
                    selected,
                    missing,
                    cancel,
                ),
                daemon=True,
                name="time-machine-prepare",
            )
            self.worker.start()

    def _work(
        self,
        scope: Scope,
        followed: frozenset[int],
        ratings: Sequence[str],
        audience: Audience | None,
        allowed: Callable[[], bool],
        selected: int | None,
        missing: frozenset[MissingArtwork],
        cancel: threading.Event,
    ) -> None:
        owner = scope[0]
        delay = 0.0
        try:
            if cancel.is_set() or not allowed():
                raise HistoryConflict("History preparation is unavailable.")
            if selected is not None:
                followed = frozenset({selected}) if selected in followed else frozenset()
            pending = (
                self.store.pending_tags(owner, followed, ratings, audience) if audience else ()
            )
            need = (
                ()
                if pending
                else self.store.todo(owner, followed, ratings, audience, PRIME_BATCH, missing)
            )
            if selected is not None and selected in followed and not pending:
                check = self.store.checkpoint(owner, selected)
                if check is not None and not check.finished:
                    need = (selected,)
            deadline = time.monotonic() + 120
            new = tuple(ident for ident in need if self.store.checkpoint(owner, ident) is None)
            names: dict[int, str] = {}
            for at in range(0, len(new), 12):
                ids = new[at : at + 12]
                profiles = self.social.trait_batch(
                    "user.getCreator", ids, owner, cancel, deadline, allowed
                )
                for ident, profile in zip(ids, profiles, strict=True):
                    if profile is None:
                        continue
                    if (
                        not isinstance(profile, dict)
                        or bounded_int(profile.get("id")) != ident
                        or (name := bounded_text(profile.get("username"), 200)) is None
                    ):
                        raise HistoryConflict("Invalid creator record.")
                    names[ident] = name
            for ident in need:
                if cancel.is_set() or not allowed() or time.monotonic() >= deadline:
                    raise HistoryConflict("History preparation did not finish.")
                checkpoint = self.store.checkpoint(owner, ident)
                if checkpoint is None:
                    if ident not in names:
                        with self.lock:
                            if not cancel.is_set():
                                self.store.defer(owner, ident)
                        continue
                    checkpoint = HistoryCursor(owner, ident, names[ident], None, False, 0)
                page = self.listing.fetch_creator(owner, ident, checkpoint.cursor, cancel, allowed)
                if not allowed():
                    raise HistoryConflict("History preparation is unavailable.")
                with self.lock:
                    if cancel.is_set():
                        break
                    self.store.put(checkpoint, page.rows, page.cursor)
            if audience is not None and audience.rules is not None and self.content is not None:
                ids = pending or self.store.pending_tags(owner, followed, ratings, audience)
                fresh: dict[int, ArtworkTags] = {}
                for at in range(0, len(ids), 12):
                    batch = ids[at : at + 12]
                    responses = self.social.trait_batch(
                        "tag.getVotableTags", batch, owner, cancel, deadline, allowed
                    )
                    for ident, payload in zip(batch, responses, strict=True):
                        if (known := normalize_artwork_tags(payload)) is not None:
                            fresh[ident] = known
                if allowed():
                    with self.lock:
                        if not cancel.is_set():
                            self.content.accept_tags(owner, audience.rules.generation, fresh)
        except (
            ContentShape,
            CoverageError,
            GatewayError,
            HistoryConflict,
            SocialError,
            OSError,
            sqlite3.Error,
        ) as error:
            with self.lock:
                if not cancel.is_set():
                    delay = 3.0
                    if isinstance(error, SocialError):
                        delay = max(delay, error.retry)
                    if isinstance(error, GatewayError):
                        delay = max(delay, error.retry_in)
                    self.failed = scope
        finally:
            with self.lock:
                self.retry_at = time.monotonic() + delay
                self.active = None
                self.job_cancel = None

    @contextmanager
    def lifecycle(self) -> Iterator[None]:
        try:
            yield
        finally:
            with self.lock:
                self.shutdown = True
                if self.job_cancel is not None:
                    self.job_cancel.set()
                worker = self.worker
            if worker is not None:
                worker.join(timeout=8)
