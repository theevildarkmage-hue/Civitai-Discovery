"""The isolated local core updater job, independent of installed app packages."""

import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Literal, Protocol

from .core_release import CoreAsset, CoreReleaseError
from .core_update_activation import CoreActivation
from .core_update_checks import CoreUpdateChecks
from .core_update_stage import runtime_image, stage_release

Phase = Literal["idle", "checking", "staging", "ready", "unavailable"]
AUTO_POLL_SECONDS = 900


class UpdateSource(Protocol):
    def manifest(self) -> bytes: ...

    def asset(self, asset: CoreAsset) -> AbstractContextManager[Iterator[bytes]]: ...


class CoreUpdates:
    def __init__(
        self,
        activation: CoreActivation,
        checks: CoreUpdateChecks,
        source: UpdateSource,
        enabled: Callable[[], bool],
    ) -> None:
        self.activation = activation
        self.checks = checks
        self.source = source
        self.enabled = enabled
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.phase: Phase = "idle"
        self.worker: threading.Thread | None = None
        self.ready_digest: str | None = None
        self.bytes = 0

    def _active(self) -> bool:
        install = self.activation.status()
        release, _ = self.activation.identity(install.active)
        return (
            install.phase == "idle"
            and release.version == self.checks.current
            and release.channel == self.checks.channel
            and not self.stop.is_set()
        )

    def status(self) -> dict[str, object]:
        verified = self.checks.verified()
        match = verified[1] if verified else None
        install = self.activation.status()
        with self.lock:
            ready = bool(match and self.ready_digest == match[1].sha256)
            return {
                "version": self.checks.current,
                "channel": self.checks.channel,
                "enabled": self.enabled(),
                "checked": verified is not None,
                "phase": "idle" if self.phase == "ready" and not ready else self.phase,
                "ready": ready,
                "available": match[0].version if match else None,
                "bytes": self.bytes,
                "total": match[1].size if match else 0,
                "outcome": install.outcome,
            }

    def _start(self, purpose: Literal["checking", "staging"], run: Callable[[], Phase]) -> bool:
        if not self.enabled() or not self._active():
            return False
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                return False
            self.phase = purpose

            def advance() -> None:
                finished: Phase = "unavailable"
                try:
                    finished = run()
                except OSError, CoreReleaseError:
                    pass
                finally:
                    with self.lock:
                        self.phase = finished

            self.worker = threading.Thread(
                target=advance, daemon=True, name=f"core-update-{purpose}"
            )
            self.worker.start()
            return True

    def check(self, *, explicit: bool = False) -> bool:
        def run() -> Phase:
            result = self.checks.check(enabled=self.enabled(), explicit=explicit)
            return "unavailable" if result == "unavailable" else "idle"

        return self._start("checking", run)

    def stage(self) -> bool:
        offer = self.checks.available()
        if offer is None:
            return False
        release, asset = offer

        def run() -> Phase:
            install = self.activation.install
            versions = install / "versions"

            def counted(blocks: Iterator[bytes]) -> Iterator[bytes]:
                total = 0
                for block in blocks:
                    if self.stop.is_set():
                        raise CoreReleaseError("package-canceled")
                    total += len(block)
                    with self.lock:
                        self.bytes = total
                    yield block

            with self.lock:
                self.bytes = 0
                self.ready_digest = None
            if (versions / asset.sha256).exists():
                with runtime_image(install, release, asset):
                    pass
            else:
                with self.source.asset(asset) as stream:
                    stage_release(versions, release, asset, counted(stream))
            with self.lock:
                self.ready_digest = asset.sha256
                self.bytes = asset.size
            return "ready"

        return self._start("staging", run)

    def apply(self) -> None:
        if not self.enabled() or not self._active():
            raise CoreReleaseError("install-unavailable")
        signed = self.checks.verified()
        if signed is None:
            raise CoreReleaseError("install-unavailable")
        receipt, match = signed
        if match is None:
            raise CoreReleaseError("install-unavailable")
        _, asset = match
        with self.lock:
            if self.ready_digest != asset.sha256 or self.phase in {"checking", "staging"}:
                raise CoreReleaseError("install-unavailable")
            self.activation.schedule(receipt, asset.sha256)

    @contextmanager
    def running(self) -> Iterator[None]:
        def tick() -> None:
            # Only an identified managed installation is allowed to read the release source.
            while not self.stop.wait(4):
                try:
                    if not self._active():
                        continue
                    self.check()
                except OSError, CoreReleaseError:
                    pass
                if self.stop.wait(AUTO_POLL_SECONDS):
                    break

        scheduler = threading.Thread(target=tick, daemon=True, name="core-update-cadence")
        scheduler.start()
        try:
            yield
        finally:
            self.stop.set()
            scheduler.join(timeout=2)
            with self.lock:
                worker = self.worker
            if worker is not None:
                worker.join(timeout=6)
