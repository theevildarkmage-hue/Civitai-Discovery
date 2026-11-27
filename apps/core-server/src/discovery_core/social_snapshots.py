"""Owner-bound complete snapshots, deliberately separate from shared archive metadata."""

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .social_gateway import SocialError, SocialGateway
from .state import atomic_write

MAX_SNAPSHOT = 4 * 1024 * 1024
STALE_AFTER = 7 * 86400
MANUAL_COOLDOWN = 15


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


class SocialSnapshots:
    def __init__(self, path: Path, gateway: SocialGateway, clock: Callable[[], float] = time.time):
        self.path = path
        self.gateway = gateway
        self.clock = clock
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker: threading.Thread | None = None
        self.job_cancel: threading.Event | None = None
        self.in_progress: int | None = None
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

    def begin(self, owner: int, allowed: Callable[[], bool]) -> None:
        with self.lock:
            if self.stop.is_set():
                raise SocialError("account-unavailable")
            if self.in_progress is not None or self.clock() < self.retry_at:
                return
            self.in_progress = owner
            self.failed = None
            cancel = threading.Event()
            self.job_cancel = cancel
            self.worker = threading.Thread(
                target=self._refresh,
                args=(owner, allowed, cancel),
                daemon=True,
                name="social-refresh",
            )
            self.worker.start()

    def erase(self, owner: int) -> None:
        with self.lock:
            if self.in_progress == owner and self.job_cancel is not None:
                self.job_cancel.set()
            if self.current is not None and self.current.owner == owner:
                if self.path.is_symlink():
                    raise SocialError("snapshot-path")
                self.path.unlink(missing_ok=True)
                self.current = None
            if self.failed == owner:
                self.failed = None

    def _refresh(self, owner: int, allowed: Callable[[], bool], cancel: threading.Event) -> None:
        delay: float = MANUAL_COOLDOWN
        try:
            if not allowed():
                raise SocialError("account-unavailable")
            reaction_counts: dict[int, int] = {}
            creator_names: dict[int, str] = {}
            reactions: dict[str, int] = {}

            def capture(names: dict[int, str], totals: dict[str, int]) -> None:
                creator_names.update(names)
                reactions.update(totals)

            followed, reacted, names, works = self.gateway.collect(
                owner,
                cancel,
                allowed,
                reaction_counts.update,
                capture,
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
            )
            payload = snap.model_dump_json()
            if len(payload.encode()) + 1 > MAX_SNAPSHOT:
                raise SocialError("request-budget")
            if not allowed() or cancel.is_set():
                raise SocialError("account-unavailable")
            credentials = self.gateway.credential()
            if credentials is None or credentials[0] != owner:
                raise SocialError("account-unavailable")
            with self.lock:
                if cancel.is_set():
                    return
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
                if self.path.is_symlink():
                    raise SocialError("snapshot-path")
                atomic_write(self.path, payload)
                self.current = snap
        except (SocialError, OSError, ValidationError) as error:
            if isinstance(error, SocialError):
                delay = max(delay, error.retry)
            with self.lock:
                if not cancel.is_set():
                    self.failed = owner
        finally:
            with self.lock:
                self.retry_at = self.clock() + (0 if cancel.is_set() else delay)
                self.retry_owner = owner
                self.in_progress = None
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
