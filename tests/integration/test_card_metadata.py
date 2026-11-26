import json

import httpx
from discovery_core.card_metadata import CREATOR_TTL, RETRY_TTL, CardMetadata, artwork_metadata
from discovery_core.social_gateway import SocialGateway
from social_fixture import OWNER, credentials, envelope


def test_count_freshness_aliases_retry_and_decrease() -> None:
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

    broker = CardMetadata(SocialGateway(credentials, httpx.MockTransport(reply)), lambda: now[0])

    def read(name: str = "Straße") -> dict[str, object]:
        return broker.read(OWNER, ((1, name, 4),), False, True, lambda: True)[1]

    assert read() == {"followers": 12, "stale": False, "avatar": False}
    now[0] = CREATOR_TTL - 1
    assert read("STRASSE")["stale"] is False
    assert provider_calls == ["Straße"]
    now[0] += 1
    assert read() == {"followers": 12, "stale": True, "avatar": False}
    now[0] += RETRY_TTL - 1
    assert read()["stale"] is True
    assert provider_calls == ["Straße", "Straße"]
    now[0] += 1
    assert read() == {"followers": 0, "stale": False, "avatar": False}
    assert len(provider_calls) == 3
    assert broker.avatar(OWNER + 1, "Straße", 4) is None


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
