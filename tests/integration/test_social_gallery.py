import json
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.archive_gallery import ArchiveGallery, GalleryOrder, GalleryWindow
from discovery_core.social_gateway import SocialError, SocialGateway
from discovery_core.social_snapshots import STALE_AFTER, SocialSnapshot, SocialSnapshots
from gallery_fixture import DAY
from social_fixture import (
    FOLLOWED,
    OWNER,
    REACTED,
    credentials,
    envelope,
    personal_archive,
    reacted_work,
)


def test_follows_and_reactions_use_only_fixed_bounded_account_reads() -> None:
    paths = []

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        assert request.headers["authorization"] == "Bearer " + credentials()[1]
        assert "cookie" not in request.headers and credentials()[1] not in str(request.url)
        paths.append(request.url.path)
        if len(paths) == 1:
            assert not request.url.params
            return envelope({"following": [FOLLOWED]})
        query = json.loads(request.url.params["input"])["json"]
        assert query["sort"] == "Newest" and query["period"] == "AllTime"
        assert "username" not in query and "Heart" in query["reactions"]
        assert query["browsingLevel"] == 31
        if len(paths) == 2:
            assert "cursor" not in query
            return envelope({"items": [reacted_work()], "nextCursor": 47})
        assert query["cursor"] == 47
        return httpx.Response(
            200,
            json={
                "result": {
                    "data": {
                        "json": {"items": []},
                        "meta": {"values": {"nextCursor": ["undefined"]}},
                    }
                }
            },
        )

    wire = SocialGateway(credentials, httpx.MockTransport(upstream))
    assert wire.collect(OWNER, Event(), lambda: True) == (
        frozenset({FOLLOWED}),
        frozenset({REACTED}),
        frozenset({"legacy alias"}),
        1,
    )
    assert paths == ["/api/trpc/user.getFollowingUsers", *["/api/trpc/image.getInfinite"] * 2]
    with pytest.raises(SocialError, match="account-unavailable"):
        wire.collect(OWNER + 1, Event(), lambda: True)
    with pytest.raises(SocialError, match="account-unavailable"):
        wire.collect(OWNER, Event(), lambda: False)
    assert len(paths) == 3


def test_dislike_only_counts_toward_completion_but_not_affinity() -> None:
    disliked = {
        "id": 61,
        "user": {"id": 995, "username": "Muted Affinity"},
        "reactions": [{"reaction": "Dislike", "userId": OWNER}],
    }

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([])
        return envelope({"items": [disliked, reacted_work()], "nextCursor": None})

    wire = SocialGateway(credentials, httpx.MockTransport(upstream))
    assert wire.collect(OWNER, Event(), lambda: True) == (
        frozenset(),
        frozenset({REACTED}),
        frozenset({"legacy alias"}),
        2,
    )


@pytest.mark.parametrize("failure", ["loop", "foreign-viewer", "redirect", "rate-limit", "shape"])
def test_failed_partial_refresh_keeps_the_complete_snapshot(tmp_path: Path, failure: str) -> None:
    now = [800]
    attempts = [0]

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([FOLLOWED])
        if attempts[0] == 0:
            return envelope({"items": [reacted_work()], "nextCursor": None})
        if failure == "loop":
            return envelope({"items": [reacted_work()], "nextCursor": "repeat"})
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://elsewhere.invalid"})
        if failure == "rate-limit":
            return httpx.Response(429, headers={"Retry-After": "90"})
        if failure == "shape":
            return envelope({"items": []})
        return envelope({"items": [reacted_work(owner=OWNER + 4)], "nextCursor": None})

    path = tmp_path / "personal-signals.json"
    wire = SocialGateway(credentials, httpx.MockTransport(upstream))
    store = SocialSnapshots(path, wire, clock=lambda: now[0])

    def saved_projection(service: SocialSnapshots) -> tuple[list[tuple[object, ...]], ...]:
        with service.scan.connect() as db:
            return (
                db.execute("SELECT * FROM reaction_publication ORDER BY slot").fetchall(),
                db.execute("SELECT * FROM reaction_follow ORDER BY generation,creator").fetchall(),
                db.execute("SELECT * FROM reaction_creator ORDER BY generation,creator").fetchall(),
                db.execute(
                    "SELECT * FROM reaction_positive_alias ORDER BY generation,name_key"
                ).fetchall(),
            )

    with store.running():
        store.begin(OWNER, lambda: True)
        assert store.worker
        store.worker.join(timeout=4)
        first, status = store.read(OWNER)
        assert first is not None and status["state"] == "ready"
        saved = saved_projection(store)
        assert all(saved)
        assert not path.exists()
        for file in tmp_path.glob("*.sqlite3*"):
            assert credentials()[1].encode() not in file.read_bytes()
        attempts[0] += 1
        now[0] += STALE_AFTER + 1
        store.begin(OWNER, lambda: True)
        assert store.worker
        store.worker.join(timeout=4)
        assert not store.worker.is_alive()
        persisted, status = store.read(OWNER)
        assert persisted == first and saved_projection(store) == saved
        for file in tmp_path.glob("*.sqlite3*"):
            assert credentials()[1].encode() not in file.read_bytes()
        assert status["state"] == "stale" and status["failed"] is True
        assert status["retryAfter"] == (90 if failure == "rate-limit" else 15)
        other, other_status = store.read(OWNER + 1)
        assert other is None and other_status == {
            "state": "missing",
            "refreshing": False,
            "failed": False,
            "retryAfter": 0,
            "generation": None,
        }
    reopened_store = SocialSnapshots(path, wire)
    reopened, _ = reopened_store.read(OWNER)
    assert reopened is not None and reopened.generation == first.generation
    assert reopened.followed == first.followed and reopened.works == first.works
    assert saved_projection(reopened_store) == saved


def test_revoking_permission_stops_follow_up_provider_calls(tmp_path: Path) -> None:
    consent = Event()
    consent.set()
    calls = []

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        consent.clear()
        return envelope([FOLLOWED])

    path = tmp_path / "personal-signals.json"
    service = SocialSnapshots(path, SocialGateway(credentials, httpx.MockTransport(upstream)))
    with service.running():
        service.begin(OWNER, consent.is_set)
        assert service.worker
        service.worker.join(timeout=4)
    assert not path.exists() and service.read(OWNER)[1]["failed"] is True
    assert calls == ["/api/trpc/user.getFollowingUsers"]


def test_personal_tiers_cover_full_window_and_use_stable_ids_before_names(tmp_path: Path) -> None:
    gallery = ArchiveGallery(personal_archive(tmp_path))
    window = GalleryWindow(DAY, "all")
    initial = SocialSnapshot(
        owner=OWNER,
        generation="0" * 32,
        completed=10,
        followed=frozenset({FOLLOWED}),
        reacted=frozenset({REACTED}),
        names=frozenset({"legacy alias", "extra 13"}),
        works=2,
    )
    followed = gallery.popular(window, ["PG"], 0, False, GalleryOrder("followed", initial, None))
    first = followed["cards"]
    assert isinstance(first, list)
    assert [c["id"] for c in first[:5]] == [10, 11, 14, 12, 4]
    new = GalleryOrder("new", initial, None)
    newest = gallery.popular(window, ["PG"], 0, False, new)
    cards = newest["cards"]
    assert isinstance(cards, list)
    assert [c["id"] for c in cards[:3]] == [4, 2, 3]
    assert [c["id"] for c in cards] == [4, 2, 3, 5, 22, 21, 20, 19, 18, 17, 16, 15]
    assert newest["hasNext"] is True
    second = gallery.popular(window, ["PG"], 12, False, new)
    assert second["cards"] == [
        {
            "id": 13,
            "creator": "Extra 13",
            "media_type": "image",
            "hasMedia": False,
            "reactions": 0,
            "works": 1,
            "stats": {},
            "position": 1,
        }
    ]
    assert second["hasNext"] is False
    absent = gallery.popular(window, ["PG"], 0, False, GalleryOrder("new", None, None))
    assert absent["cards"] == []
    empty = initial.model_copy(
        update={"followed": frozenset(), "reacted": frozenset(), "names": frozenset()}
    )
    complete = gallery.popular(window, ["PG"], 0, False, GalleryOrder("new", empty, None))
    assert complete == gallery.popular(window, ["PG"], 0, False)
    assert gallery.popular(window, ["PG"], 12, False, GalleryOrder("new", empty, None)) == (
        gallery.popular(window, ["PG"], 12, False)
    )
