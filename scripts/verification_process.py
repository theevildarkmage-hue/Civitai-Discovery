"""Bound an owned command and clean up descendants on completion or cancellation."""

import ctypes
import os
import queue
import signal
import subprocess  # noqa: S404
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import BinaryIO

TIMEOUT = 124
INTERRUPTED = 130
SUPERVISOR_ERROR = 125
HEARTBEAT = 15.0
TEST_START = "[verify:test] START "
TEST_END = "[verify:test] END "
TEST_FAILURE = "[verify:test] FAIL "
RELEASE = b"G"
LINUX_CLEANUP_SECONDS = 2.0

if sys.platform == "win32":
    PROCESS_GROUP_FLAGS = subprocess.CREATE_NEW_PROCESS_GROUP
else:
    PROCESS_GROUP_FLAGS = 0


def terminate_as_interrupt(_signal: int, _frame: FrameType | None) -> None:
    """Run the normal owned-tree cleanup when a POSIX runner cancels a stage."""
    raise KeyboardInterrupt


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]
    flags: int


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]
    basic: _BasicLimits


class _WindowsJob:
    kernel: ctypes.CDLL
    handle: int | None

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows process containment is unavailable on this platform.")
        # https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel = kernel
        kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.POINTER(_ExtendedLimits),
            wintypes.DWORD,
        )
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(
            self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def assign(self, pid: int) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows process containment is unavailable on this platform.")
        child = self.kernel.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
        if not child:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.kernel.AssignProcessToJobObject(self.handle, child):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.kernel.CloseHandle(child)

    def close(self) -> None:
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def _kill_group(pid: int) -> None:
    if sys.platform != "win32":
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _clean_linux_children() -> bool:
    """Kill and reap only children of this dedicated release gate."""
    if sys.platform != "linux":
        return False
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    deadline = time.monotonic() + LINUX_CLEANUP_SECONDS
    while time.monotonic() < deadline:
        try:
            while os.waitpid(-1, os.WNOHANG)[0] != 0:
                if time.monotonic() >= deadline:
                    return False
        except ChildProcessError:
            return True
        for pid in children.read_text(encoding="ascii").split():
            # No other thread in this dedicated gate reaps children. An exited
            # child remains a zombie until the next wait, so its PID stays owned.
            try:
                os.kill(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.025)
    return False


def _release_linux(argv: Sequence[str]) -> int:
    # Chromium can leave the test's process group. A dedicated subreaper
    # adopts its descendants when the command or their immediate parent exits.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = (ctypes.c_int, *([ctypes.c_ulong] * 4))
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        print("[verify] Could not establish Linux descendant containment.", flush=True)
        return SUPERVISOR_ERROR
    cancelled = False

    def cancel(_signal: int, _frame: FrameType | None) -> None:
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGTERM, cancel)
    status = INTERRUPTED
    try:
        if not cancelled:
            command = subprocess.Popen(argv, stdin=subprocess.DEVNULL)  # noqa: S603
            while not cancelled and command.poll() is None:
                time.sleep(0.025)
            if command.returncode is not None:
                status = command.returncode
    except (OSError, ValueError) as issue:
        print(f"[verify] Could not launch the owned command ({type(issue).__name__}).", flush=True)
        status = SUPERVISOR_ERROR
    finally:
        try:
            cleaned = _clean_linux_children()
        except OSError, ValueError:
            cleaned = False
        if not cleaned:
            print("[verify] Could not clean up the owned Linux descendants.", flush=True)
    return status if cleaned else SUPERVISOR_ERROR


def _release_gate(argv: Sequence[str]) -> int:
    # On Windows this uses the actual Python executable, so a virtualenv
    # launcher cannot spawn a child before the parent attaches the Job Object.
    if sys.stdin.buffer.read(1) != RELEASE or not argv:
        return SUPERVISOR_ERROR
    if sys.platform == "linux":
        return _release_linux(argv)
    return subprocess.run(argv, stdin=subprocess.DEVNULL, check=False).returncode  # noqa: S603


def _pump(stream: BinaryIO, output: queue.Queue[bytes | None], stopped: threading.Event) -> None:
    try:
        while not stopped.is_set() and (line := stream.readline(16384)):
            while not stopped.is_set():
                try:
                    output.put(line, timeout=0.25)
                    break
                except queue.Full:
                    pass
    finally:
        while not stopped.is_set():
            try:
                output.put(None, timeout=0.25)
                break
            except queue.Full:
                pass


@dataclass(frozen=True)
class StageResult:
    name: str
    status: int
    seconds: float
    reason: str
    last_test: str | None
    failed_tests: tuple[str, ...]


def run_stage(
    name: str,
    command: Sequence[str],
    cwd: Path,
    environment: Mapping[str, str],
    emit: Callable[[str], None],
    *,
    timeout: float,
    test_timeout: float | None = None,
    heartbeat: float = HEARTBEAT,
) -> StageResult:
    started = time.monotonic()
    emit(f"[verify] START {name} (budget {timeout:g}s)")
    job: _WindowsJob | None = None
    child: subprocess.Popen[bytes] | None = None
    reader: threading.Thread | None = None
    stopped = threading.Event()
    output: queue.Queue[bytes | None] = queue.Queue(maxsize=256)
    active_test: str | None = None
    last_test: str | None = None
    failed_tests: list[str] = []
    test_started = started
    reason = "completed"
    status = SUPERVISOR_ERROR

    def consume(raw: bytes) -> None:
        nonlocal active_test, last_test, test_started
        message = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        emit(message)
        progress = message.lstrip(".FsxE")  # Pytest may append a quiet outcome without a newline.
        if progress.startswith(TEST_START):
            active_test = last_test = progress.removeprefix(TEST_START)
            test_started = time.monotonic()
        elif progress.startswith(TEST_END):
            active_test = None
        elif progress.startswith(TEST_FAILURE) and len(failed_tests) < 64:
            case = progress.removeprefix(TEST_FAILURE)
            if case not in failed_tests:
                failed_tests.append(case)

    try:
        if os.name == "nt":
            job = _WindowsJob()
        executable = getattr(sys, "_base_executable", sys.executable) if job else sys.executable
        child = subprocess.Popen(  # noqa: S603
            (executable, "-u", str(Path(__file__).resolve()), "--release-gate", *command),
            cwd=cwd,
            env={**environment, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8:replace"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=job is None,
            creationflags=PROCESS_GROUP_FLAGS,
        )
        if job is not None:
            job.assign(child.pid)
        assert child.stdin is not None and child.stdout is not None
        reader = threading.Thread(target=_pump, args=(child.stdout, output, stopped), daemon=True)
        reader.start()
        child.stdin.write(RELEASE)
        child.stdin.close()
        next_heartbeat = started + heartbeat
        while True:
            now = time.monotonic()
            if now >= started + timeout:
                status, reason = TIMEOUT, "stage deadline exceeded"
                break
            if active_test and test_timeout and now >= test_started + test_timeout + 5:
                status, reason = TIMEOUT, "test watchdog did not return after its deadline"
                break
            if now >= next_heartbeat:
                emit(
                    f"[verify] RUNNING {name} ({now - started:.0f}/{timeout:g}s)"
                    + (f" - {active_test} ({now - test_started:.0f}s)" if active_test else "")
                )
                next_heartbeat = now + heartbeat
            if child.poll() is not None:
                status = child.returncode
                reason = (
                    "test timeout"
                    if status == TIMEOUT
                    else "completed"
                    if status == 0
                    else "command failed"
                )
                break
            try:
                raw = output.get(timeout=0.2)
            except queue.Empty:
                continue
            if raw is not None:
                consume(raw)
    except KeyboardInterrupt:
        status, reason = INTERRUPTED, "interrupted"
    except (OSError, ValueError) as error:
        status, reason = (
            SUPERVISOR_ERROR,
            f"supervisor could not start or release the owned command ({type(error).__name__})",
        )
    finally:
        if job is not None:
            job.close()
        if child is not None:
            if sys.platform == "linux" and child.poll() is None:
                # Let the subreaper close even the descendants of commands that
                # start a new session before crossing the hard cleanup deadline.
                child.terminate()
                try:
                    if child.wait(timeout=LINUX_CLEANUP_SECONDS + 1) == SUPERVISOR_ERROR:
                        status, reason = SUPERVISOR_ERROR, "Linux descendant cleanup failed"
                except subprocess.TimeoutExpired:
                    _kill_group(child.pid)
                    status, reason = (
                        SUPERVISOR_ERROR,
                        "Linux descendant cleanup exceeded its deadline",
                    )
            elif job is None and sys.platform != "linux":
                _kill_group(child.pid)
            if child.poll() is None:
                child.kill()  # Also closes an unassigned release gate after a setup error.
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                status, reason = SUPERVISOR_ERROR, "owned command did not exit after cleanup"
            if reader is not None:
                drain_until = time.monotonic() + 2
                while time.monotonic() < drain_until:
                    try:
                        remaining = output.get(timeout=0.1)
                    except queue.Empty:
                        if not reader.is_alive():
                            break
                        continue
                    if remaining is None:
                        break
                    consume(remaining)
                stopped.set()
                reader.join(timeout=0.25)
            if child.stdin is not None and not child.stdin.closed:
                child.stdin.close()
            if child.stdout is not None and (reader is None or not reader.is_alive()):
                child.stdout.close()
    elapsed = round(time.monotonic() - started, 2)
    outcome = "PASS" if status == 0 else "TIMEOUT" if status == TIMEOUT else "FAIL"
    emit(
        f"[verify] {outcome} {name} ({elapsed:g}s): {reason}, exit {status}"
        + (f"; last test: {last_test}" if status and last_test else "")
    )
    return StageResult(name, status, elapsed, reason, last_test, tuple(failed_tests))


if __name__ == "__main__":
    sys.exit(
        _release_gate(sys.argv[2:]) if sys.argv[1:2] == ["--release-gate"] else SUPERVISOR_ERROR
    )
