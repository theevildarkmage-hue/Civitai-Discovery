import json
from pathlib import Path

import httpx
from discovery_core.profile_import import ImportProgress, ProfileImport
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import REFRESH_AGE, SocialSnapshots
from social_fixture import OWNER, credentials, envelope, reacted_work

APP = "my-profile"
APPROVAL = "a" * 64


def test_profile_schedule_survives_restart_and_reuses_only_committed_pages(tmp_path: Path) -> None:
    now = [1_800_000_000]
    calls: list[int | None] = []

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([482])
        cursor = json.loads(request.url.params["input"])["json"].get("cursor")
        calls.append(cursor)
        if cursor == 7 and len(calls) == 2:
            return httpx.Response(503)
        if cursor is None:
            return envelope(
                {
                    "items": [{**reacted_work(12), "otherAccountData": "excluded-private-field"}],
                    "nextCursor": 7,
                }
            )
        assert cursor == 7
        return envelope({"items": [reacted_work(12), reacted_work(13)], "nextCursor": None})

    gateway = SocialGateway(credentials, httpx.MockTransport(provider))
    path = tmp_path / "social.json"
    store = SocialSnapshots(path, gateway, lambda: now[0])
    with store.running():
        store.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert store.worker is None
        store.set_schedule(OWNER, APP, APPROVAL, True)
        now[0] += 9
        store.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert store.worker is None
        now[0] += 1
        store.schedule(OWNER + 1, APP, APPROVAL, lambda: True)
        store.schedule(OWNER, APP, "b" * 64, lambda: True)
        assert store.worker is None
        store.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert store.worker is not None
        store.worker.join(4)
        assert not store.worker.is_alive()
        assert store.read(OWNER)[0] is None and store.read(OWNER)[1]["failed"] is True
        assert store.profile_progress(OWNER, APP)["works"] == 1
        assert store.profile_progress(OWNER + 1, APP)["works"] == 0
        assert calls == [None, 7]
        data = store.journal.path.read_bytes()
        assert b"excluded-private-field" not in data
        assert credentials()[1].encode() not in data

    restarted = SocialSnapshots(path, gateway, lambda: now[0])
    with restarted.running():
        assert restarted.schedule_enabled(OWNER, APPROVAL)
        assert restarted.profile_progress(OWNER, APP)["pages"] == 1
        now[0] += 59
        restarted.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert restarted.worker is None
        now[0] += 1
        restarted.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert restarted.worker is not None
        restarted.worker.join(4)
        assert not restarted.worker.is_alive()
        assert calls == [None, 7, 7]
        snapshot, _ = restarted.read(OWNER)
        assert snapshot is not None and snapshot.works == 2
        assert snapshot.reactions == {"Heart": 2} and snapshot.followed == frozenset({482})
        assert restarted.profile_progress(OWNER, APP)["pages"] == 0
        now[0] += REFRESH_AGE - 1
        worker = restarted.worker
        restarted.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert restarted.worker is worker
        other = OWNER + 1
        restarted.set_schedule(other, APP, APPROVAL, True)
        restarted.erase(OWNER)
        assert not restarted.schedule_enabled(OWNER, APPROVAL)
        assert restarted.schedule_enabled(other, APPROVAL)
        now[0] += 30
        restarted.schedule(OWNER, APP, APPROVAL, lambda: True)
        assert restarted.worker is worker and calls == [None, 7, 7]


def test_legacy_profile_journal_neither_displays_nor_resumes_another_owner(tmp_path: Path) -> None:
    journal = ProfileImport(tmp_path / "legacy-profile.sqlite")
    old = ImportProgress(1, 1, 2)
    journal.append(OWNER, old, 100, ([(12, 56, "Synthetic creator", frozenset({"Heart"}))], 7))
    assert journal.progress(OWNER, 101) == old
    assert journal.progress(OWNER + 1, 101) is None
    assert journal.load(OWNER + 1, 101) == []
    assert journal.progress(OWNER, 101) is None
