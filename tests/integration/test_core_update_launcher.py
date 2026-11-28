"""The updater must own and stop its child with the native platform policy."""

import os
import subprocess  # noqa: S404
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from discovery_core import core_update_launcher as launcher
from discovery_core.managed_readiness import BOOT_PREFIX, BOOT_VARIABLE
from discovery_core.runtime_scratch import runtime_projection, sweep_runtime_images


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


def test_inherited_lease_protects_projection_after_launcher_releases_handle(tmp_path: Path) -> None:
    scratch = tmp_path / "runtime-scratch"
    abandoned_unknown = scratch / ("boot-" + "a" * 32)
    abandoned_unknown.mkdir(parents=True)
    (abandoned_unknown / "operator-copy.txt").write_bytes(b"unrelated")
    code = (
        "import os, time\n"
        f"print({BOOT_PREFIX.decode()!r} + 'normal ' + os.environ[{BOOT_VARIABLE!r}], flush=True)\n"
        "time.sleep(30)\n"
    )
    python = Path(getattr(sys, "_base_executable", sys.executable))
    with runtime_projection(scratch) as (work, parent_lease):
        asset = work / "fixture-runtime.txt"
        asset.write_text("owned", encoding="utf-8")
        with launcher.owned_runtime(
            python, ("-u", "-c", code), trial=True, context={}, lease=parent_lease
        ) as runtime:
            assert runtime.await_ready(budget=8)
            parent_lease.close()
            sweep_runtime_images(scratch)
            assert asset.read_text(encoding="utf-8") == "owned"
            assert runtime.child.poll() is None
        assert runtime.child.poll() is not None
        sweep_runtime_images(scratch)
        assert not work.exists()
    assert list(scratch.iterdir()) == [abandoned_unknown]
    assert (abandoned_unknown / "operator-copy.txt").read_bytes() == b"unrelated"


def test_sweep_reclaims_projection_left_by_abrupt_worker_exit(tmp_path: Path) -> None:
    scratch = tmp_path / "runtime-scratch"
    code = """
import os
import sys
from pathlib import Path
from discovery_core.runtime_scratch import runtime_projection
with runtime_projection(Path(sys.argv[1])) as (work, lease):
    (work / "runtime-marker.txt").write_bytes(b"unpublished fixture")
    os._exit(17)
"""
    python = Path(getattr(sys, "_base_executable", sys.executable))
    ended = subprocess.run(  # noqa: S603
        (str(python), "-c", code, str(scratch)),
        timeout=8,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    assert ended.returncode == 17
    projections = [entry for entry in scratch.iterdir() if entry.is_dir()]
    assert len(projections) == 1
    assert (projections[0] / "runtime-marker.txt").is_file()
    sweep_runtime_images(scratch)
    assert not list(scratch.iterdir())


@pytest.mark.parametrize("trial", [True, False])
def test_recovery_listener_cannot_confirm_a_trial(trial: bool) -> None:
    code = (
        "import os, time\n"
        f"print({BOOT_PREFIX.decode()!r} + 'recovery ' + os.environ[{BOOT_VARIABLE!r}], flush=True)\n"
        "time.sleep(30)\n"
    )
    python = Path(getattr(sys, "_base_executable", sys.executable))
    with launcher.owned_runtime(python, ("-u", "-c", code), trial=trial, context={}) as runtime:
        assert runtime.await_ready(budget=3) is not trial
        assert runtime.child.poll() is None
    assert runtime.child.poll() is not None
