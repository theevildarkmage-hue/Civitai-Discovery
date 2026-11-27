import json
from pathlib import Path

import httpx
from discovery_core.card_metadata import CardMetadata, artwork_metadata
from discovery_core.follower_counts import CREATOR_TTL, RETRY_TTL, FollowerCounts
from discovery_core.social_gateway import SocialGateway
from social_fixture import OWNER, credentials, envelope


def test_count_freshness_aliases_retry_and_decrease(tmp_path: Path) -> None:
    now = [0.0]
    provider_calls: list[str] = []
    value: list[int | None] = [12, None, 0]

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/user.getCreator")
        assert request.method == "GET"
        name = json.loads(request.url.params["input"])["0"]["json"]["username"]
        provider_calls.append(name)
        count = value.pop(0)
        if count is None:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json=[
                envelope(
                    {
                        "id": 4,
                        "username": "STRASSE",
                        "profilePicture": {"url": "https://wrong.invalid/avatar.png"},
                        "stats": {"followerCountAllTime": count},
                    }
                ).json()
            ],
        )

    counts = FollowerCounts(tmp_path / "counts.sqlite", lambda: now[0])
    broker = CardMetadata(
        SocialGateway(credentials, httpx.MockTransport(reply)), counts, lambda: now[0]
    )

    def read(name: str = "Straße") -> dict[str, object]:
        return broker.read(OWNER, ((1, name, 4),), False, True, lambda: True)[1]

    assert read() == {"followers": 12, "stale": False, "avatar": False, "emerging": True}
    now[0] = CREATOR_TTL - 1
    assert read("STRASSE")["stale"] is False
    assert provider_calls == ["Straße"]
    now[0] += 1
    assert read() == {"followers": 12, "stale": True, "avatar": False, "emerging": True}
    now[0] += RETRY_TTL - 1
    assert read()["stale"] is True
    assert provider_calls == ["Straße", "Straße"]
    now[0] += 1
    assert read() == {"followers": 0, "stale": False, "avatar": False, "emerging": True}
    assert len(provider_calls) == 3
    assert broker.avatar(OWNER + 1, "Straße", 4) is None


def test_creator_size_has_an_exact_boundary_and_unknown_is_not_small(tmp_path: Path) -> None:
    counts = FollowerCounts(tmp_path / "counts.sqlite", lambda: 10)
    counts.record(OWNER, [(10, "Small", 999), (11, "Boundary", 1000)], 10)
    broker = CardMetadata(
        SocialGateway(credentials, httpx.MockTransport(lambda _: httpx.Response(503))),
        counts,
        lambda: 10,
    )
    readings = broker.read(
        OWNER,
        ((1, "Small", 10), (2, "Boundary", 11), (3, "Unknown", 12)),
        False,
        False,
        lambda: True,
    )
    assert readings[1]["emerging"] is True
    assert readings[2]["emerging"] is False
    assert 3 not in readings


def test_reaction_projection_ignores_other_viewers_and_unknown_keys() -> None:
    assert artwork_metadata(
        {
            "id": 9,
            "reactions": [
                {"userId": OWNER, "reaction": "Heart"},
                {"userId": OWNER + 1, "reaction": "Laugh"},
            ],
            "stats": {"heartCountAllTime": 0, "likeCountAllTime": True, "privateCount": 5},
        },
        9,
        OWNER,
    ) == {"reactions": ["Heart"], "stats": {"heartCount": 0}}
    assert artwork_metadata({"id": True, "reactions": []}, 1, OWNER) is None
    assert artwork_metadata({"id": 9, "reactions": ["not-a-reaction"]}, 9, OWNER) is None


def test_authoritative_observations_survive_restart_and_reject_old_writes(tmp_path: Path) -> None:
    now = [100.0]
    path = tmp_path / "counts.sqlite"
    counts = FollowerCounts(path, lambda: now[0])
    counts.record(OWNER, [(4, "Straße", 12), (5, "Another", 999)], 50)
    counts.record(OWNER, [(4, "STRASSE", 0)], 60)
    counts.record(OWNER, [(4, "Straße", 7)], 55)
    counts.record(OWNER, [(4, "New Name", None)], 70)
    counts.record(OWNER, [(5, "STRASSE", 1000)], 45)
    counts.record(OWNER + 1, [(5, "Straße", 8)], 71)
    counts = FollowerCounts(path, lambda: now[0])
    assert counts.resolve(OWNER, ("STRASSE", "New Name")) == {"strasse": 4, "new name": 4}
    assert counts.resolve(OWNER + 1, ("Straße",)) == {"strasse": 5}
    assert counts.lookup(OWNER + 2, (4, 5)) == {}
    assert counts.lookup(OWNER, (4, 5))[4].count == 0
    assert counts.lookup(OWNER, (4, 5))[4].at == 60
    assert counts.lookup(OWNER, (4, 5))[5].count == 999
    now[0] = 60 + CREATOR_TTL - 1
    assert not counts.reserve(OWNER, (4,))
    now[0] += 1
    assert not counts.lookup(OWNER, (4,))[4].fresh(now[0])
    assert counts.reserve(OWNER, (4, 4)) == (4,)
    assert not counts.reserve(OWNER, (4,))
    now[0] += RETRY_TTL
    assert counts.reserve(OWNER, (4,)) == (4,)
