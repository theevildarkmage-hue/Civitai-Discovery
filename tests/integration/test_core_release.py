import base64
import json
from pathlib import Path
from threading import Event, Thread
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core import core_update_checks
from discovery_core.core_release import (
    MAX_RECEIPT,
    RELEASE_CONTEXT,
    CoreReleaseError,
    select_upgrade,
    verify_release_document,
    version_key,
)
from discovery_core.core_update_checks import CHECK_INTERVAL, CoreUpdateChecks
from discovery_core.state import atomic_write


def release(version: str, platform: str = "windows-x64") -> dict[str, Any]:
    return {
        "product": "civitai-discovery",
        "version": version,
        "channel": "preview" if "-" in version else "stable",
        "tag": f"v{version}",
        "source_commit": "b" * 40,
        "assets": [
            {
                "platform": platform,
                "name": f"civitai-discovery-{version}-{platform}.zip",
                "sha256": "a" * 64,
                "size": 9_010,
            }
        ],
    }


def signed(
    key: Ed25519PrivateKey,
    *releases: dict[str, Any],
    prefix: bytes = RELEASE_CONTEXT,
    issued: int = 100,
    expires: int = 200,
) -> bytes:
    payload = json.dumps(
        {"schema": 1, "issued_at": issued, "expires_at": expires, "releases": releases}
    )
    raw = payload.encode()
    return json.dumps(
        {
            "payload": base64.b64encode(raw).decode(),
            "signature": base64.b64encode(key.sign(prefix + raw)).decode(),
        }
    ).encode()


def test_release_selection_keeps_stable_stable_and_allows_preview_graduation() -> None:
    key = Ed25519PrivateKey.generate()
    receipt = signed(
        key,
        release("4.0.0"),
        release("4.0.1-beta.2"),
        release("4.0.1-beta.10"),
        release("4.0.1"),
        release("5.0.0-rc.1"),
        release("5.0.0", "linux-x64"),
    )
    document = verify_release_document(receipt, key.public_key(), 150)
    stable = select_upgrade(document, "4.0.0", "stable", "windows-x64")
    assert stable and stable[0].version == "4.0.1" and stable[1].size == 9_010
    assert select_upgrade(document, "4.0.1", "stable", "windows-x64") is None
    linux = select_upgrade(document, "4.0.0", "stable", "linux-x64")
    assert linux and linux[0].version == "5.0.0" and linux[1].platform == "linux-x64"
    preview = select_upgrade(document, "4.0.0-rc.7", "preview", "windows-x64")
    assert preview and preview[0].version == "5.0.0-rc.1"
    graduate = select_upgrade(document, "4.0.0-rc.7", "preview", "linux-x64")
    assert graduate and graduate[0].channel == "stable"
    assert version_key("4.0.1-beta.10") > version_key("4.0.1-beta.2")
    with pytest.raises(CoreReleaseError, match="installed-channel-mismatch"):
        select_upgrade(document, "4.0.1", "preview", "windows-x64")


@pytest.mark.parametrize(
    "issue",
    [
        "identity",
        "tag",
        "mutable-ref",
        "asset-path",
        "dup-release",
        "dup-platform",
        "wrong-platform",
        "size",
        "digest",
    ],
)
def test_release_rejects_malformed_signed_identity(issue: str) -> None:
    key = Ed25519PrivateKey.generate()
    entry = release("4.2.0")
    asset = entry["assets"][0]
    changes = {
        "identity": (entry, "channel", "preview"),
        "tag": (entry, "tag", "4.2.0"),
        "mutable-ref": (entry, "source_commit", "main"),
        "asset-path": (asset, "name", "../" + asset["name"]),
        "dup-platform": (entry, "assets", [asset, asset]),
        "wrong-platform": (asset, "platform", "linux-x64"),
        "size": (asset, "size", 0),
        "digest": (asset, "sha256", ""),
    }
    if issue == "dup-release":
        receipt = signed(key, entry, entry)
    else:
        target, field, value = changes[issue]
        target[field] = value
        receipt = signed(key, entry)
    with pytest.raises(CoreReleaseError, match="unverified-release"):
        verify_release_document(receipt, key.public_key(), 100)


def test_release_checks_key_domain_clock_and_receipt_size() -> None:
    key = Ed25519PrivateKey.generate()
    entry = release("4.2.0")
    receipt = signed(key, entry)
    valid = verify_release_document(receipt, key.public_key(), 199)
    assert len(valid.releases) == 1
    with pytest.raises(CoreReleaseError, match="unverified-release"):
        verify_release_document(receipt, Ed25519PrivateKey.generate().public_key(), 100)
    with pytest.raises(CoreReleaseError, match="unverified-release"):
        verify_release_document(signed(key, entry, prefix=b"module review"), key.public_key(), 100)
    with pytest.raises(CoreReleaseError, match="release-size"):
        verify_release_document(receipt.ljust(MAX_RECEIPT + 1), key.public_key(), 100)
    for now in (99, 200):
        with pytest.raises(CoreReleaseError, match="release-expired"):
            verify_release_document(receipt, key.public_key(), now)


def test_update_checks_record_attempts_before_io_and_keep_manual_action(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    now = [150]
    attempts: list[int] = []
    path = tmp_path / "check.json"

    def source() -> bytes:
        attempts.append(now[0])
        assert path.is_file()
        if len(attempts) == 3:
            raise TimeoutError("test source interrupted")
        return signed(key, release("4.1.0"), expires=2 * CHECK_INTERVAL)

    def boot() -> CoreUpdateChecks:
        return CoreUpdateChecks(
            path, key.public_key(), source, "4.0.0", "stable", "windows-x64", lambda: now[0]
        )

    assert boot().check(enabled=False) == boot().check(enabled=False, explicit=True) == "disabled"
    assert attempts == [] and not path.exists()
    assert boot().check(enabled=True) == "checked"
    now[0] += 1
    assert boot().check(enabled=True) == "recent"
    assert boot().check(enabled=True, explicit=True) == "checked"
    now[0] += CHECK_INTERVAL - 1
    assert boot().check(enabled=True) == "recent"
    now[0] += 1
    assert boot().check(enabled=True) == "unavailable"
    assert boot().check(enabled=True) == "recent"
    assert attempts == [150, 151, CHECK_INTERVAL + 151]
    available = boot().available()
    assert available and available[0].version == "4.1.0"


def test_expired_newer_release_receipt_rejects_replayed_stale_metadata(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    now = [250]
    manifest = [signed(key, release("4.2.0"), issued=200, expires=300)]
    service = CoreUpdateChecks(
        tmp_path / "check.json",
        key.public_key(),
        lambda: manifest[0],
        "4.0.0",
        "stable",
        "windows-x64",
        lambda: now[0],
    )
    assert service.check(enabled=True) == "checked"
    assert service.available() is not None
    now[0] = 300
    manifest[0] = signed(key, release("4.1.0"), issued=100, expires=400)
    assert service.check(enabled=True, explicit=True) == "unavailable"
    assert service.available() is None
    manifest[0] = signed(key, release("4.3.0"), issued=290, expires=410)
    assert service.check(enabled=True, explicit=True) == "checked"
    available = service.available()
    assert available and available[0].version == "4.3.0"


def test_concurrent_check_cannot_launch_second_source_read(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    started, complete = Event(), Event()

    def load() -> bytes:
        started.set()
        assert complete.wait(2)
        return signed(key)

    service = CoreUpdateChecks(
        tmp_path / "check.json",
        key.public_key(),
        load,
        "4.0.0",
        "stable",
        "windows-x64",
        lambda: 150,
    )
    results: list[str] = []
    worker = Thread(target=lambda: results.append(service.check(enabled=True)), daemon=True)
    worker.start()
    try:
        assert started.wait(2)
        assert service.check(enabled=True, explicit=True) == "busy"
    finally:
        complete.set()
        worker.join(3)
    assert not worker.is_alive() and results == ["checked"]
    assert service.available() is None


def test_status_poll_cannot_hold_a_receipt_open_during_atomic_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    current = CoreUpdateChecks(
        tmp_path / "check.json",
        key.public_key(),
        lambda: signed(key, release("4.1.0")),
        "4.0.0",
        "stable",
        "windows-x64",
        lambda: 150,
    )
    entered, release_write, reader_entered, reader_finished = (Event() for _ in range(4))

    def write(path: Path, payload: str) -> None:
        if json.loads(payload)["verified"]:
            entered.set()
            assert release_write.wait(3)
        atomic_write(path, payload)

    monkeypatch.setattr(core_update_checks, "atomic_write", write)
    answers: list[object] = []

    def reader() -> None:
        reader_entered.set()
        answers.append(current.available())
        reader_finished.set()

    checked: list[str] = []
    worker = Thread(target=lambda: checked.append(current.check(enabled=True)), daemon=True)
    poll = Thread(target=reader, daemon=True)
    worker.start()
    try:
        assert entered.wait(2)
        poll.start()
        assert reader_entered.wait(2)
        assert not reader_finished.wait(0.1)
    finally:
        release_write.set()
        worker.join(3)
        if poll.ident is not None:
            poll.join(3)
    assert not worker.is_alive() and not poll.is_alive() and checked == ["checked"]
    assert len(answers) == 1 and answers[0] is not None
