"""Owner-local application update checks and their persistent attempt cadence."""

import base64
import binascii
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, ValidationError

from .core_release import (
    MAX_RECEIPT,
    CoreAsset,
    CoreChannel,
    CorePlatform,
    CoreRelease,
    CoreReleaseError,
    ReleaseModel,
    authenticate_release_document,
    select_upgrade,
    verify_release_document,
)
from .state import atomic_write

CHECK_INTERVAL = 24 * 60 * 60
MAX_STATE = 2 * MAX_RECEIPT
CheckOutcome = Literal["disabled", "busy", "recent", "checked", "unavailable"]


class CheckReceipt(ReleaseModel):
    attempted: Annotated[int, Field(ge=0)] | None = None
    verified: Annotated[str, Field(max_length=MAX_STATE)] | None = None


class CoreUpdateChecks:
    def __init__(
        self,
        receipt: Path,
        key: Ed25519PublicKey,
        load: Callable[[], bytes],
        current: str,
        channel: CoreChannel,
        platform: CorePlatform,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.receipt = receipt
        self.key = key
        # The core launcher supplies a configured source with hard I/O bounds.
        # Browser requests can never supply download hosts, paths or keys.
        self.load = load
        self.current = current
        self.channel = channel
        self.platform = platform
        self.clock = clock
        self.lock = threading.Lock()
        self.state_lock = threading.Lock()

    def _read(self) -> CheckReceipt:
        with self.state_lock:
            if self.receipt.is_symlink():
                raise CoreReleaseError("release-state")
            try:
                with self.receipt.open("rb") as handle:
                    raw = handle.read(MAX_STATE + 1)
            except FileNotFoundError:
                return CheckReceipt()
        if len(raw) > MAX_STATE:
            raise CoreReleaseError("release-state")
        return CheckReceipt.model_validate_json(raw)

    def _write(self, receipt: CheckReceipt) -> None:
        with self.state_lock:
            atomic_write(self.receipt, receipt.model_dump_json())

    def available(self) -> tuple[CoreRelease, CoreAsset] | None:
        verified = self.verified()
        return verified[1] if verified else None

    def verified(self) -> tuple[bytes, tuple[CoreRelease, CoreAsset] | None] | None:
        try:
            receipt = self._read().verified
            if receipt is None:
                return None
            raw = base64.b64decode(receipt, validate=True)
            doc = verify_release_document(raw, self.key, int(self.clock()))
            return raw, select_upgrade(doc, self.current, self.channel, self.platform)
        except OSError, ValidationError, CoreReleaseError, binascii.Error:
            return None

    def check(self, *, enabled: bool, explicit: bool = False) -> CheckOutcome:
        if not enabled:
            return "disabled"
        if not self.lock.acquire(blocking=False):
            return "busy"
        try:
            before = self._read()
            now = int(self.clock())
            if (
                not explicit
                and before.attempted is not None
                and now - before.attempted < CHECK_INTERVAL
            ):
                return "recent"
            # Save admission before I/O so failure or a process restart cannot hammer the source.
            attempted = CheckReceipt(attempted=now, verified=before.verified)
            self._write(attempted)
            received = self.load()
            doc = verify_release_document(received, self.key, int(self.clock()))
            select_upgrade(doc, self.current, self.channel, self.platform)
            if before.verified is not None:
                try:
                    prior = authenticate_release_document(
                        base64.b64decode(before.verified, validate=True), self.key
                    )
                except ValidationError, binascii.Error, CoreReleaseError:
                    prior = None
                if prior and doc.issued_at <= prior.issued_at and doc != prior:
                    return "unavailable"
            self._write(
                CheckReceipt(attempted=now, verified=base64.b64encode(received).decode("ascii"))
            )
            return "checked"
        except OSError, ValidationError, CoreReleaseError:
            return "unavailable"
        finally:
            self.lock.release()
