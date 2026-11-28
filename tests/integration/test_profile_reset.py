import time
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.follower_counts import FollowerCounts
from discovery_core.identity import SessionState
from discovery_core.modules import ModuleRegistry, ModuleUnavailable
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.state import Recovery, SettingsStore
from social_fixture import OWNER, credentials, envelope


def test_account_reset_does_not_publish_a_held_import(tmp_path: Path) -> None:
    reached, release = Event(), Event()

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([451])
        assert request.url.path.endswith("image.getInfinite")
        reached.set()
        assert release.wait(4)
        return envelope({"items": [], "nextCursor": None})

    source = tmp_path / "social.json"
    prior = SocialSnapshot(
        owner=OWNER,
        generation="a" * 32,
        completed=int(time.time()),
        followed=frozenset({452}),
        reacted=frozenset(),
        names=frozenset(),
        works=0,
    )
    source.write_text(prior.model_dump_json(), encoding="utf-8")
    snapshots = SocialSnapshots(source, SocialGateway(credentials, httpx.MockTransport(provider)))
    with snapshots.running():
        snapshots.begin(OWNER, lambda: True)
        assert reached.wait(3)
        try:
            snapshots.erase(OWNER + 1)
            assert source.is_file() and snapshots.read(OWNER)[0] == prior
            assert snapshots.read(OWNER)[1]["refreshing"] is True
            snapshots.erase(OWNER)
            assert not source.exists() and snapshots.read(OWNER)[0] is None
        finally:
            release.set()
        assert snapshots.worker is not None
        snapshots.worker.join(3)
        assert not snapshots.worker.is_alive()
        assert not source.exists() and snapshots.read(OWNER)[1]["failed"] is False
        snapshots.begin(OWNER, lambda: True)
        snapshots.worker.join(3)
        latest = snapshots.read(OWNER)[0]
        assert latest is not None and latest.followed == frozenset({451})
        assert not source.exists()
        reopened = SocialSnapshots(source, snapshots.gateway)
        reopened_activity, status = reopened.read(OWNER)
        assert reopened_activity is not None and status["state"] == "ready"
        assert reopened_activity.generation == latest.generation
        assert reopened_activity.followed == latest.followed and reopened_activity.works == 0
        assert reopened.read(OWNER + 1)[0] is None


def test_reset_removes_only_the_matching_legacy_receipt_after_owner_changes(tmp_path: Path) -> None:
    source = tmp_path / "social.json"
    saved = SocialSnapshot(
        owner=OWNER,
        generation="a" * 32,
        completed=int(time.time()),
        followed=frozenset({452}),
        reacted=frozenset(),
        names=frozenset(),
        works=0,
    ).model_dump_json()
    source.write_text(saved, encoding="utf-8")

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([451])
        return envelope({"items": [], "nextCursor": None})

    changed = OWNER + 1
    gateway = SocialGateway(lambda: (changed, credentials()[1]), httpx.MockTransport(provider))
    snapshots = SocialSnapshots(source, gateway)
    with snapshots.running():
        snapshots.begin(changed, lambda: True)
        assert snapshots.worker is not None
        snapshots.worker.join(3)
        assert not snapshots.worker.is_alive()
        current, _ = snapshots.read(changed)
        assert current is not None and current.followed == frozenset({451})
        assert source.read_text(encoding="utf-8") == saved
        snapshots.erase(OWNER + 2)
        assert source.read_text(encoding="utf-8") == saved
        snapshots.erase(OWNER)
        assert not source.exists()
        assert snapshots.read(changed)[0] == current
        assert snapshots.read(OWNER)[0] is None
    reopened = SocialSnapshots(source, gateway)
    assert reopened.read(OWNER)[0] is None
    activity, _ = reopened.read(changed)
    assert activity is not None and activity.generation == current.generation


def test_cleared_followers_cannot_be_restored_by_an_earlier_observation(tmp_path: Path) -> None:
    now = [100.0]
    counts = FollowerCounts(tmp_path / "followers.sqlite", lambda: now[0])
    counts.record(OWNER, [(451, "Aster", 19)], 98)
    counts.record(OWNER + 1, [(451, "Aster", 28)], 99)
    counts.erase(OWNER)
    counts.record(OWNER, [(451, "Aster", 21)], 99.5)
    assert not counts.lookup(OWNER, [451]) and not counts.resolve(OWNER, ["Aster"])
    assert counts.lookup(OWNER + 1, [451])[451].count == 28
    now[0] = 101
    counts.record(OWNER, [(451, "Aster", 25)], 101)
    assert counts.resolve(OWNER, ["Aster"]) == {"aster": 451}
    assert counts.lookup(OWNER, [451])[451].count == 25


def test_reset_rechecks_owner_and_clears_the_matching_pending_scan(tmp_path: Path) -> None:
    snapshots = SocialSnapshots(tmp_path / "signals.json", SocialGateway(credentials))
    snapshots.scan.begin(OWNER, "fixture-approval", 100)
    broker = ModuleRegistry(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        Recovery(tmp_path / "boot.json"),
        lambda _: [],
        social=snapshots,
    )
    original = SessionState(authenticated=True, owner_id=OWNER)
    other = SessionState(authenticated=True, owner_id=OWNER + 1)
    with pytest.raises(ModuleUnavailable, match="Local discovery data is unavailable"):
        broker.erase_private_discovery(original, fresh=lambda: other)
    assert snapshots.scan.progress(OWNER, 101) is not None
    assert snapshots.scan.progress(OWNER + 1, 101) is None
    broker.erase_private_discovery(original, fresh=lambda: original)
    assert snapshots.scan.progress(OWNER, 101) is None
