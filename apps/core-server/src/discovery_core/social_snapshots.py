"""Owner-bound complete snapshots, deliberately separate from shared archive metadata."""

import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .profile_import import ImportProgress, ProfileImport
from .social_gateway import ReactionPage, SocialError, SocialGateway
from .state import atomic_write

MAX_SNAPSHOT = 4 * 1024 * 1024
STALE_AFTER = 7 * 86400
MANUAL_COOLDOWN = 15
REFRESH_AGE = 86400
ATTEMPT_COOLDOWN = 60
OPT_IN_DELAY = 10


ProviderID = Annotated[int, Field(gt=0, le=9_007_199_254_740_991)]
CreatorKey = Annotated[str, Field(min_length=1, max_length=600)]


class SocialSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    owner: ProviderID
    generation: str = Field(pattern=r"^[a-f0-9]{32}$")
    completed: int = Field(ge=0)
    followed: frozenset[ProviderID] = Field(max_length=50_000)
    reacted: frozenset[ProviderID] = Field(max_length=50_000)
    names: frozenset[CreatorKey] = Field(max_length=50_000)
    works: int = Field(ge=0, le=50_000)
    creator_names: dict[ProviderID, CreatorKey] = Field(default_factory=dict, max_length=50_000)
    reactions: dict[CreatorKey, Annotated[int, Field(gt=0, le=50_000)]] = Field(
        default_factory=dict,
        max_length=5,
    )
    reaction_counts: dict[ProviderID, Annotated[int, Field(gt=0, le=50_000)]] = Field(
        default_factory=dict,
        max_length=50_000,
    )
    activity_creator_counts: dict[ProviderID, Annotated[int, Field(gt=0, le=50_000)]] = Field(
        default_factory=dict,
        max_length=50_000,
    )


class SocialSnapshots:
    def __init__(self, path: Path, gateway: SocialGateway, clock: Callable[[], float] = time.time):
        self.path = path
        self.journal = ProfileImport(path.with_suffix(".profile-import.sqlite3"))
        self.gateway = gateway
        self.clock = clock
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker: threading.Thread | None = None
        self.job_cancel: threading.Event | None = None
        self.in_progress: int | None = None
        self.profile_app: str | None = None
        self.scheduled = False
        self.follow_changes: dict[int, bool] = {}
        self.failed: int | None = None
        self.retry_at = 0.0
        self.retry_owner: int | None = None
        self.current = self._read()

    def _read(self) -> SocialSnapshot | None:
        try:
            if self.path.is_symlink():
                return None
            with self.path.open("rb") as file:
                data = file.read(MAX_SNAPSHOT + 1)
            if len(data) <= MAX_SNAPSHOT:
                return SocialSnapshot.model_validate_json(data)
        except OSError, ValidationError:
            pass
        return None

    def read(self, owner: int) -> tuple[SocialSnapshot | None, dict[str, object]]:
        with self.lock:
            snap = self.current
            if snap is not None and snap.owner != owner:
                snap = None
            now = int(self.clock())
            return snap, {
                "state": "ready"
                if snap and now - snap.completed < STALE_AFTER
                else "stale"
                if snap
                else "missing",
                "refreshing": self.in_progress == owner
                and not (self.job_cancel and self.job_cancel.is_set()),
                "failed": self.failed == owner,
                "retryAfter": max(0, int(self.retry_at - now)) if self.retry_owner == owner else 0,
                "generation": snap.generation if snap else None,
            }

    def profile_progress(self, owner: int, app: str) -> dict[str, object]:
        with self.lock:
            can_stop = bool(
                self.in_progress == owner
                and self.profile_app == app
                and self.job_cancel
                and not self.job_cancel.is_set()
            )
            try:
                progress = self.journal.progress(owner, int(self.clock()))
            except OSError, sqlite3.Error, SocialError:
                progress = None
            return {
                "canStop": can_stop,
                "draining": bool(
                    self.in_progress == owner and self.job_cancel and self.job_cancel.is_set()
                ),
                "pages": progress.pages if progress else 0,
                "works": progress.works if progress else 0,
                "follows": progress.follows if progress else 0,
            }

    def begin(
        self,
        owner: int,
        allowed: Callable[[], bool],
        *,
        profile: str | None = None,
        approval: str = "",
    ) -> None:
        with self.lock:
            if self.stop.is_set():
                raise SocialError("account-unavailable")
            if self.in_progress is not None or self.clock() < self.retry_at:
                return
            self._begin(owner, allowed, profile, approval, scheduled=False)

    def _begin(
        self,
        owner: int,
        allowed: Callable[[], bool],
        profile: str | None,
        approval: str,
        *,
        scheduled: bool,
    ) -> None:
        if approval:
            self.journal.attempted(owner, approval, int(self.clock()))
        self.in_progress = owner
        self.profile_app = profile
        self.scheduled = scheduled
        self.follow_changes.clear()
        self.failed = None
        cancel = threading.Event()
        self.job_cancel = cancel
        self.worker = threading.Thread(
            target=self._refresh,
            args=(owner, allowed, cancel, profile is not None),
            daemon=True,
            name="social-refresh",
        )
        self.worker.start()

    def schedule(self, owner: int, app: str, approval: str, allowed: Callable[[], bool]) -> None:
        """Called only by the idle core scheduler. A read-only UI status never starts a job."""
        with self.lock:
            now = int(self.clock())
            if self.stop.is_set() or self.in_progress is not None or now < self.retry_at:
                return
            consent = self.journal.consent(owner, approval)
            if (
                consent is None
                or now < consent.opted_at + OPT_IN_DELAY
                or (consent.last_attempt and now < consent.last_attempt + ATTEMPT_COOLDOWN)
                or (
                    self.current is not None
                    and self.current.owner == owner
                    and now < self.current.completed + REFRESH_AGE
                )
            ):
                return

            def still_consented() -> bool:
                if not allowed():
                    return False
                with self.lock:
                    return bool(
                        self.job_cancel
                        and not self.job_cancel.is_set()
                        and self.journal.consent(owner, approval)
                    )

            self._begin(owner, still_consented, app, approval, scheduled=True)

    def schedule_enabled(self, owner: int, approval: str) -> bool:
        with self.lock:
            return self.journal.consent(owner, approval) is not None

    def set_schedule(self, owner: int, app: str, approval: str, enabled: bool) -> None:
        with self.lock:
            self.journal.set_consent(owner, approval, enabled, int(self.clock()))
            if (
                not enabled
                and self.in_progress == owner
                and self.profile_app == app
                and self.scheduled
                and self.job_cancel
            ):
                self.job_cancel.set()

    def cancel_profile(self, owner: int, app: str) -> None:
        with self.lock:
            if self.in_progress == owner and self.profile_app == app and self.job_cancel:
                if app == "my-profile":
                    self.journal.set_consent(owner, "", False, int(self.clock()))
                self.job_cancel.set()

    def erase(self, owner: int) -> None:
        with self.lock:
            if self.in_progress == owner and self.job_cancel is not None:
                self.job_cancel.set()
                self.follow_changes.clear()
            if self.current is not None and self.current.owner == owner:
                if self.path.is_symlink():
                    raise SocialError("snapshot-path")
                self.path.unlink(missing_ok=True)
                self.current = None
            self.journal.clear(owner, forget=True)
            if self.failed == owner:
                self.failed = None

    def apply_confirmed_follow(
        self, owner: int, generation: str, creator: int, following: bool
    ) -> SocialSnapshot | None:
        with self.lock:
            current = self.current
            if current is None or current.owner != owner or current.generation != generation:
                return None
            if (creator in current.followed) == following:
                if self.in_progress == owner and len(self.follow_changes) < 2048:
                    self.follow_changes[creator] = following
                return current
            members = current.followed | {creator} if following else current.followed - {creator}
            if len(members) > 50_000:
                return None
            updated = current.model_copy(update={"followed": members})
            self._write(updated)
            if self.in_progress == owner and len(self.follow_changes) < 2048:
                self.follow_changes[creator] = following
            self.current = updated
            return updated

    def _write(self, snapshot: SocialSnapshot) -> None:
        payload = snapshot.model_dump_json()
        if len(payload.encode()) + 1 > MAX_SNAPSHOT:
            raise SocialError("request-budget")
        if self.path.is_symlink():
            raise SocialError("snapshot-path")
        atomic_write(self.path, payload)

    def _refresh(
        self,
        owner: int,
        allowed: Callable[[], bool],
        cancel: threading.Event,
        profile: bool,
    ) -> None:
        delay: float = MANUAL_COOLDOWN
        try:
            if not allowed():
                raise SocialError("account-unavailable")
            reaction_counts: dict[int, int] = {}
            creator_names: dict[int, str] = {}
            reactions: dict[str, int] = {}
            activity_counts: dict[int, int] = {}

            def capture(
                names: dict[int, str], totals: dict[str, int], counts: dict[int, int]
            ) -> None:
                creator_names.update(names)
                reactions.update(totals)
                activity_counts.update(counts)

            def checkpoint(ordinal: int, page: ReactionPage, works: int, follows: int) -> None:
                with self.lock:
                    if cancel.is_set():
                        raise SocialError("account-unavailable")
                    self.journal.append(
                        owner, ImportProgress(ordinal, works, follows), int(self.clock()), page
                    )

            saved = []
            if profile:
                with self.lock:
                    if cancel.is_set():
                        return
                    saved = self.journal.load(owner, int(self.clock()))
            followed, reacted, names, works = self.gateway.collect(
                owner,
                cancel,
                allowed,
                reaction_counts.update,
                capture,
                saved=saved,
                record_page=checkpoint if profile else None,
            )
            snap = SocialSnapshot(
                owner=owner,
                generation=uuid.uuid4().hex,
                completed=int(self.clock()),
                followed=followed,
                reacted=reacted,
                names=names,
                works=works,
                reaction_counts=reaction_counts,
                creator_names=creator_names,
                reactions=reactions,
                activity_creator_counts=activity_counts,
            )
            if not allowed() or cancel.is_set():
                raise SocialError("account-unavailable")
            credentials = self.gateway.credential()
            if credentials is None or credentials[0] != owner:
                raise SocialError("account-unavailable")
            with self.lock:
                if cancel.is_set():
                    return
                if self.follow_changes:
                    latest = set(followed)
                    for creator, desired in self.follow_changes.items():
                        if desired:
                            latest.add(creator)
                        else:
                            latest.discard(creator)
                    if len(latest) > 50_000:
                        raise SocialError("request-budget")
                    followed = frozenset(latest)
                    snap = snap.model_copy(update={"followed": followed})
                old = self.current
                if (
                    old is not None
                    and old.owner == owner
                    and any(
                        original >= 25 and new * 5 < original * 3
                        for original, new in (
                            (old.works, works),
                            (len(old.followed), len(followed)),
                        )
                    )
                ):
                    raise SocialError("snapshot-shrank")
                self._write(snap)
                self.current = snap
                self.journal.clear(owner)
        except (SocialError, OSError, ValidationError, sqlite3.Error) as error:
            if isinstance(error, SocialError):
                delay = max(delay, error.retry)
            with self.lock:
                if not cancel.is_set():
                    self.failed = owner
                    if isinstance(error, SocialError) and str(error) in {
                        "profile-page-cap",
                        "provider-cursor",
                        "snapshot-shrank",
                    }:
                        try:
                            self.journal.clear(owner)
                        except OSError, sqlite3.Error, SocialError:
                            pass
        finally:
            with self.lock:
                self.retry_at = self.clock() + (0 if cancel.is_set() else delay)
                self.retry_owner = owner
                self.in_progress = None
                self.profile_app = None
                self.scheduled = False
                self.follow_changes.clear()
                self.job_cancel = None

    @contextmanager
    def running(self) -> Iterator[None]:
        try:
            yield
        finally:
            with self.lock:
                self.stop.set()
                if self.job_cancel is not None:
                    self.job_cancel.set()
                worker = self.worker
            if worker is not None:
                worker.join(timeout=8)
