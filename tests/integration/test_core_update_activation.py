from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core import core_update_activation as activation
from discovery_core.core_release import CoreReleaseError
from discovery_core.core_update_activation import CoreActivation
from test_core_release import release, signed


def entry(version: str, sha: str) -> dict[str, Any]:
    info = release(version)
    info["assets"][0]["sha256"] = sha * 64
    return info


def open_install(
    root: Path, key: Ed25519PrivateKey, now: list[int], version: str = "4.0.0"
) -> CoreActivation:
    coordinator = CoreActivation(
        root / "install", root / "data", key.public_key(), "windows-x64", lambda: now[0]
    )
    coordinator.initialize(signed(key, entry(version, "a")), "a" * 64)
    return coordinator


def test_version_switch_commits_only_after_the_exact_trial_is_ready(tmp_path: Path) -> None:
    key, now = Ed25519PrivateKey.generate(), [120]
    coordinator = open_install(tmp_path, key, now, "4.0.0-beta.3")
    update = signed(key, entry("4.0.0", "b"), issued=110)
    old, trial = coordinator.begin_boot()
    assert old.digest == "a" * 64 and not trial
    coordinator.schedule(update, "b" * 64)
    assert coordinator.status().active == old and coordinator.status().phase == "scheduled"
    candidate, trial = coordinator.begin_boot()
    assert candidate.digest == "b" * 64 and trial
    assert coordinator.status().active == old
    with pytest.raises(CoreReleaseError, match="install-trial-mismatch"):
        coordinator.settle_trial(old, ready=True)
    assert coordinator.settle_trial(candidate, ready=True) == candidate
    assert coordinator.status().outcome == "installed"
    now[0] = 210
    assert coordinator.begin_boot() == (candidate, False)  # installed releases still start offline
    assert coordinator.identity(candidate)[0].channel == "stable"
    with pytest.raises(CoreReleaseError, match="install-not-upgrade"):
        coordinator.schedule(
            signed(key, entry("5.0.0-beta.1", "c"), issued=210, expires=300), "c" * 64
        )
    assert coordinator.begin_boot() == (candidate, False)


@pytest.mark.parametrize("failure", ["failed-trial", "interrupted-trial", "expired-schedule"])
def test_rollback_keeps_installed_channel_and_disjoint_data(tmp_path: Path, failure: str) -> None:
    data = tmp_path / "data"
    data.mkdir()
    archive = data / "archive.sqlite3"
    archive.write_bytes(b"owned archive canary")
    key, now = Ed25519PrivateKey.generate(), [120]
    coordinator = open_install(tmp_path, key, now)
    old = coordinator.status().active
    coordinator.schedule(signed(key, entry("4.1.0", "b"), issued=110), "b" * 64)
    if failure == "expired-schedule":
        now[0] = 200
    else:
        pending, trial = coordinator.begin_boot()
        assert trial
        if failure == "failed-trial":
            assert coordinator.settle_trial(pending, ready=False) == old
    reopened = CoreActivation(
        tmp_path / "install", data, key.public_key(), "windows-x64", lambda: now[0]
    )
    assert reopened.begin_boot() == (old, False)
    assert (
        reopened.identity(old)[0].version == "4.0.0" and reopened.status().outcome == "rolled-back"
    )
    assert archive.read_bytes() == b"owned archive canary"


def test_activation_fail_closed_on_invalid_install_roots_and_write_faults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, now = Ed25519PrivateKey.generate(), [120]
    with pytest.raises(CoreReleaseError, match="install-overlaps-data"):
        CoreActivation(
            tmp_path / "install", tmp_path / "install" / "data", key.public_key(), "windows-x64"
        )
    coordinator = open_install(tmp_path, key, now)
    coordinator.schedule(signed(key, entry("4.1.0", "b")), "b" * 64)
    saved = coordinator.state.read_bytes()

    def fail(*_: object) -> None:
        raise OSError("fixture commit interruption")

    with monkeypatch.context() as held:
        held.setattr(activation, "atomic_write", fail)
        with pytest.raises(OSError, match="fixture commit interruption"):
            coordinator.begin_boot()
    assert coordinator.state.read_bytes() == saved and coordinator.status().phase == "scheduled"
    pending, trial = coordinator.begin_boot()
    assert trial and pending.digest == "b" * 64
