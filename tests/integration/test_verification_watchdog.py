"""Probe the actual verifier against hanging tests and orphaned child processes."""

import os
import signal
import socket
import sys
import textwrap
import time
from pathlib import Path

import pytest

from scripts.verification_process import INTERRUPTED, TIMEOUT, run_stage, terminate_as_interrupt
from scripts.verify_pytest import LIMIT_ENV, TRACE_ENV

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_a_hung_case_fails_with_its_name_and_stack(tmp_path: Path, phase: str) -> None:
    case = tmp_path / "test_synthetic_watchdog.py"
    case.write_text(
        "import time\nimport pytest\n"
        "@pytest.fixture\n"
        "def resource():\n"
        f"    if {phase == 'setup'}: time.sleep(60)\n"
        "    yield\n"
        f"    if {phase == 'teardown'}: time.sleep(60)\n"
        "def test_sample(resource):\n"
        f"    if {phase == 'call'}: time.sleep(60)\n",
        encoding="utf-8",
    )
    trace = tmp_path / "timeout-trace.log"
    lines: list[str] = []
    result = run_stage(
        "synthetic pytest",
        (
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-c",
            str(ROOT / "pyproject.toml"),
            "--rootdir",
            str(tmp_path),
            str(case),
        ),
        ROOT,
        {**os.environ, LIMIT_ENV: "1", TRACE_ENV: str(trace)},
        lines.append,
        timeout=15,
        test_timeout=1,
        heartbeat=0.5,
    )
    assert result.status == TIMEOUT and result.reason == "test timeout"
    assert result.seconds < 15 and result.last_test is not None
    assert result.last_test.endswith("test_synthetic_watchdog.py::test_sample")
    assert any("RUNNING synthetic pytest" in line for line in lines)
    assert any("TIMEOUT" in line and "test_sample" in line for line in lines)
    diagnostic = trace.read_text(encoding="utf-8")
    assert "Timeout" in diagnostic and "test_synthetic_watchdog.py" in diagnostic


@pytest.mark.parametrize("exit_mode", ["timeout", "success", "interrupt", "terminate"])
@pytest.mark.parametrize("detached", [False, True])
def test_all_exit_modes_close_owned_descendants(
    tmp_path: Path, exit_mode: str, detached: bool
) -> None:
    marker = tmp_path / "owned-port"
    listener = textwrap.dedent("""
        import socket, sys, time
        from pathlib import Path
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen()
            ready = Path(sys.argv[1])
            pending = ready.with_suffix('.pending')
            pending.write_text(str(server.getsockname()[1]), encoding='ascii')
            # Publish readiness only after the listener port is fully written.
            pending.replace(ready)
            time.sleep(60)
        """)
    launcher = textwrap.dedent("""
        import subprocess, sys, time
        from pathlib import Path
        detached = sys.argv[4] == 'detached'
        options = {}
        if detached and sys.platform == 'linux':
            options['start_new_session'] = True
        if detached and sys.platform == 'win32':
            options['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen((sys.executable, '-c', sys.argv[1], sys.argv[2]), **options)
        deadline = time.monotonic() + 5
        while not Path(sys.argv[2]).is_file() and time.monotonic() < deadline:
            time.sleep(.02)
        assert Path(sys.argv[2]).is_file()
        print('owned listener started', flush=True)
        if sys.argv[3] == 'hang': time.sleep(60)
        """)
    lines: list[str] = []

    def report(line: str) -> None:
        lines.append(line)
        if exit_mode == "interrupt" and line == "owned listener started":
            raise KeyboardInterrupt
        if exit_mode == "terminate" and line == "owned listener started":
            if os.name != "posix":
                terminate_as_interrupt(signal.SIGTERM, None)
            else:
                previous = signal.signal(signal.SIGTERM, terminate_as_interrupt)
                try:
                    signal.raise_signal(signal.SIGTERM)
                finally:
                    signal.signal(signal.SIGTERM, previous)

    result = run_stage(
        "synthetic process tree",
        (
            sys.executable,
            "-c",
            launcher,
            listener,
            str(marker),
            "exit" if exit_mode == "success" else "hang",
            "detached" if detached else "inherited",
        ),
        ROOT,
        os.environ,
        report,
        timeout=3,
        heartbeat=0.5,
    )
    assert "owned listener started" in lines
    assert (result.status, result.reason) == {
        "timeout": (TIMEOUT, "stage deadline exceeded"),
        "success": (0, "completed"),
        "interrupt": (INTERRUPTED, "interrupted"),
        "terminate": (INTERRUPTED, "interrupted"),
    }[exit_mode]
    port = int(marker.read_text(encoding="ascii"))
    deadline = time.monotonic() + 3
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                pass
        except OSError:
            break
        assert time.monotonic() < deadline, "The verifier left its owned listener running."
        time.sleep(0.05)


def test_failure_is_reported_before_the_next_case_and_persisted(tmp_path: Path) -> None:
    case = tmp_path / "test_synthetic_failure.py"
    case.write_text(
        "def test_first():\n    assert False, 'synthetic verification failure'\n\n"
        "def test_later():\n    assert True\n",
        encoding="utf-8",
    )
    lines: list[str] = []
    result = run_stage(
        "synthetic failure",
        (
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-c",
            str(ROOT / "pyproject.toml"),
            "--rootdir",
            str(tmp_path),
            str(case),
        ),
        ROOT,
        os.environ,
        lines.append,
        timeout=15,
    )
    assert result.status == 1 and result.reason == "command failed"
    assert len(result.failed_tests) == 1
    assert result.failed_tests[0].endswith("test_synthetic_failure.py::test_first (call)")
    failure = next(i for i, line in enumerate(lines) if "[verify:test] FAIL" in line)
    later = next(
        i for i, line in enumerate(lines) if "[verify:test] START" in line and "test_later" in line
    )
    assert failure < later and "synthetic verification failure" in lines[failure + 1]
    assert "[verify:test] at test_synthetic_failure.py:2" in lines[failure:later]
