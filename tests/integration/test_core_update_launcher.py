"""The updater must own and stop its child with the native platform policy."""

import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from discovery_core import core_update_launcher as launcher
from discovery_core.managed_readiness import BOOT_PREFIX, BOOT_VARIABLE


@pytest.mark.parametrize("platform", ("win32", "linux"))
def test_launch_uses_platform_flags_and_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str
) -> None:
    child = Mock(pid=13_579, stdout=BytesIO(), **{"poll.return_value": 0})
    popen = Mock(return_value=child)
    job = Mock()
    make_job = Mock(return_value=job)
    kill_group = Mock()
    process_api = SimpleNamespace(DEVNULL=-3, PIPE=-1, STDOUT=-2, Popen=popen)
    if platform == "win32":
        process_api.CREATE_NEW_PROCESS_GROUP = 0x200
        process_api.CREATE_NO_WINDOW = 0x08000000

    monkeypatch.setattr(launcher, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(launcher, "subprocess", process_api)
    monkeypatch.setattr(launcher, "os", SimpleNamespace(environ={}, killpg=kill_group))
    monkeypatch.setattr(launcher, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(launcher, "WindowsJob", make_job)

    with launcher.owned_runtime(tmp_path / "fixture", (), trial=False, context={}):
        if platform == "win32":
            make_job.assert_called_once_with()
            job.assign.assert_called_once_with(child.pid)
        else:
            make_job.assert_not_called()

    popen.assert_called_once()
    options = popen.call_args.kwargs
    if platform == "win32":
        assert options["creationflags"] == 0x08000200
        assert options["start_new_session"] is False
        job.close.assert_called_once_with()
        kill_group.assert_not_called()
    else:
        assert options["creationflags"] == 0
        assert options["start_new_session"] is True
        kill_group.assert_called_once_with(child.pid, 9)
        job.close.assert_not_called()
    child.wait.assert_called_once_with(timeout=launcher.STOP_TIMEOUT)


def test_native_owned_child_reports_ready_and_is_reaped() -> None:
    code = (
        "import os, time\n"
        f"print({BOOT_PREFIX.decode()!r} + 'normal ' + os.environ[{BOOT_VARIABLE!r}], flush=True)\n"
        "time.sleep(30)\n"
    )
    python = Path(getattr(sys, "_base_executable", sys.executable))
    with launcher.owned_runtime(python, ("-u", "-c", code), trial=True, context={}) as runtime:
        assert runtime.await_ready(budget=8)
        assert runtime.child.poll() is None
    assert runtime.child.poll() is not None
