"""Own the app child so a failed trial cannot replace or strand the known-good runtime."""

import os
import secrets
import signal
import subprocess  # noqa: S404
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

from .core_release import CoreReleaseError
from .core_update_activation import ApprovedBuild, CoreActivation
from .core_update_stage import prune_staged_versions, runtime_image
from .managed_readiness import BOOT_PREFIX, BOOT_VARIABLE
from .process_job import WindowsJob
from .runtime_scratch import sweep_runtime_images
from .state import installation_lock

BOOT_TIMEOUT = 18.0
STOP_TIMEOUT = 4.0


def _readiness(output: BinaryIO, markers: frozenset[bytes], initialized: threading.Event) -> None:
    try:
        while line := output.readline(1024):
            if line.rstrip(b"\r\n") in markers:
                initialized.set()
    except OSError:
        return


class OwnedRuntime:
    def __init__(self, child: subprocess.Popen[bytes], initialized: threading.Event) -> None:
        self.child = child
        self.initialized = initialized

    def await_ready(self, budget: float = BOOT_TIMEOUT) -> bool:
        deadline = time.monotonic() + budget
        while self.child.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if self.initialized.wait(min(0.1, remaining)):
                return self.child.poll() is None
        return False

    def wait(self) -> int:
        return self.child.wait()


@contextmanager
def owned_runtime(
    executable: Path,
    args: Sequence[str],
    *,
    trial: bool,
    context: Mapping[str, str],
    lease: BinaryIO | None = None,
) -> Iterator[OwnedRuntime]:
    nonce = secrets.token_urlsafe(32)
    env = {**os.environ, **context, BOOT_VARIABLE: nonce}
    windows = sys.platform == "win32"
    job = WindowsJob() if windows else None
    child: subprocess.Popen[bytes] | None = None
    reader: threading.Thread | None = None
    try:
        creationflags = 0
        startup = None
        pass_fds: tuple[int, ...] = ()
        inherited_handle = None
        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            if lease is not None:
                import msvcrt

                inherited_handle = msvcrt.get_osfhandle(lease.fileno())
                startup = subprocess.STARTUPINFO(
                    lpAttributeList={"handle_list": [inherited_handle]}
                )
        elif lease is not None:
            pass_fds = (lease.fileno(),)
        if inherited_handle is not None:
            os.set_handle_inheritable(inherited_handle, True)
        try:
            child = subprocess.Popen(  # noqa: S603
                (str(executable), *args),
                cwd=executable.parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
                start_new_session=not windows,
                startupinfo=startup,
                pass_fds=pass_fds,
            )
        finally:
            if inherited_handle is not None:
                os.set_handle_inheritable(inherited_handle, False)
        if job is not None:
            job.assign(child.pid)
        assert child.stdout is not None
        initialized = threading.Event()
        modes = (b"normal ",) if trial else (b"normal ", b"recovery ")
        markers = frozenset(BOOT_PREFIX + mode + nonce.encode("ascii") for mode in modes)
        reader = threading.Thread(
            target=_readiness,
            args=(child.stdout, markers, initialized),
            name="managed-runtime-output",
            daemon=True,
        )
        reader.start()
        yield OwnedRuntime(child, initialized)
    finally:
        if job is not None:
            job.close()
        if child is not None:
            if sys.platform != "win32":
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
            if child.poll() is None:
                child.kill()
            child.wait(timeout=STOP_TIMEOUT)
            if reader is not None:
                reader.join(timeout=STOP_TIMEOUT)
                if reader.is_alive():
                    raise CoreReleaseError("core-output-cleanup")
            if child.stdout is not None:
                child.stdout.close()


class CoreLauncher:
    def __init__(
        self,
        activation: CoreActivation,
        arguments: Sequence[str],
        context: Mapping[str, str] | None = None,
    ) -> None:
        self.activation = activation
        self.arguments = tuple(arguments)
        self.context = dict(context or {})

    def _run(self, build: ApprovedBuild, trial: bool) -> int:
        release, asset = self.activation.identity(build, require_fresh=trial)
        with (
            runtime_image(self.activation.install, release, asset) as (executable, lease),
            owned_runtime(
                executable, self.arguments, trial=trial, context=self.context, lease=lease
            ) as runtime,
        ):
            if not runtime.await_ready():
                raise CoreReleaseError("core-startup-failed")
            if trial:
                self.activation.settle_trial(build, ready=True)
            print(f"Civitai Discovery {release.version} ({release.channel}) is ready.", flush=True)
            return runtime.wait()

    def run(self) -> int:
        with installation_lock(self.activation.install / "launcher-lock"):
            sweep_runtime_images(self.activation.install / "runtime-scratch")
            while True:
                build, trial = self.activation.begin_boot()
                state = self.activation.status()
                retained = {state.active.digest, build.digest}
                if state.pending is not None:
                    retained.add(state.pending.digest)
                with suppress(OSError):
                    prune_staged_versions(self.activation.install, frozenset(retained))
                try:
                    status = self._run(build, trial)
                except CoreReleaseError, OSError, subprocess.SubprocessError:
                    if not trial or self.activation.status().phase != "trial":
                        raise
                    self.activation.settle_trial(build, ready=False)
                    continue
                if status != 0 or self.activation.status().phase != "scheduled":
                    return status
