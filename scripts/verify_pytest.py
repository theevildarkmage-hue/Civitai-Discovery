"""Per-case timeout covering fixture setup, the test, and fixture teardown."""

import faulthandler
import os
import sys
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import BinaryIO

import pytest

from scripts.verification_process import TEST_END, TEST_FAILURE, TEST_START, TIMEOUT

TEST_SECONDS = 180
LIMIT_ENV = "DISCOVERY_VERIFY_TEST_SECONDS"
TRACE_ENV = "DISCOVERY_VERIFY_TIMEOUT_TRACE"


def case_limit() -> int:
    raw = os.environ.get(LIMIT_ENV, str(TEST_SECONDS))
    try:
        result = int(raw)
    except ValueError:
        result = 0
    if not 1 <= result <= TEST_SECONDS:
        raise pytest.UsageError(f"{LIMIT_ENV} must be between 1 and {TEST_SECONDS} seconds.")
    return result


def timeout_case(node: str, seconds: int, done: threading.Event, trace: BinaryIO) -> None:
    if done.is_set():
        return
    trace.write(f"\n[verify:test] TIMEOUT {node} after {seconds}s (setup/call/teardown)\n".encode())
    trace.flush()
    if os.environ.get(TRACE_ENV):
        stream = sys.__stderr__
        if stream is not None:
            stream.write(
                f"\n[verify:test] TIMEOUT {node} after {seconds}s. See timeout-trace.log.\n"
            )
            stream.flush()
    os._exit(TIMEOUT)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.failed and (reporter := item.config.pluginmanager.get_plugin("terminalreporter")):
        reporter.write_line(f"{TEST_FAILURE}{item.nodeid} ({report.when})")
        crash = getattr(report.longrepr, "reprcrash", None)
        message = getattr(crash, "message", "")
        if isinstance(message, str) and message:
            summary = message.splitlines()[0][:400]
            reporter.write_line(f"[verify:test] {summary}")
        # Report the exact test-side call site, never a private absolute path.
        traceback = getattr(report.longrepr, "reprtraceback", None)
        for entry in reversed(getattr(traceback, "reprentries", ())):
            location = getattr(entry, "reprfileloc", None)
            source = getattr(location, "path", None)
            line = getattr(location, "lineno", None)
            if (
                isinstance(source, str)
                and type(line) is int
                and Path(source).name == item.path.name
            ):
                reporter.write_line(f"[verify:test] at {item.path.name}:{line}")
                break
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, object, object]:
    seconds = case_limit()
    done = threading.Event()
    started = time.monotonic()
    location = os.environ.get(TRACE_ENV)
    target = sys.__stderr__
    if location is not None:
        trace = Path(location).open("ab", buffering=0)
    elif target is not None:
        trace = os.fdopen(os.dup(target.fileno()), "wb", buffering=0)
    else:
        raise RuntimeError("No verification diagnostic stream is available.")
    reporter = item.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(TEST_START + item.nodeid)
    faulthandler.dump_traceback_later(seconds, file=trace)
    watchdog = threading.Timer(
        seconds + 0.25, timeout_case, args=(item.nodeid, seconds, done, trace)
    )
    watchdog.daemon = True
    watchdog.start()
    try:
        return (yield)
    finally:
        done.set()
        watchdog.cancel()
        faulthandler.cancel_dump_traceback_later()
        trace.close()
        if reporter is not None:
            reporter.write_line(f"{TEST_END}{item.nodeid} ({time.monotonic() - started:.2f}s)")
