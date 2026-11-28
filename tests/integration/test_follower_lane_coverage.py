import json
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.archive_gallery import Cover
from discovery_core.follower_counts import FollowerCounts
from discovery_core.recommendations import MAX_WIRE_COVERS, Context
from discovery_core.social_gateway import SocialError, SocialGateway
from social_fixture import OWNER, credentials, envelope


def test_followers_become_due_at_24h_and_retries_remain_bounded(tmp_path: Path) -> None:
    seconds = [10_000.0]
    store = FollowerCounts(tmp_path / "followers.sqlite", lambda: seconds[0])
    store.record(OWNER, [(41, "Synthetic", 0)], seconds[0])
    seconds[0] += 24 * 60 * 60 - 1
    assert store.reserve(OWNER, [41]) == ()
    seconds[0] += 1
    assert store.reserve(OWNER, [41]) == (41,)
    assert store.reserve(OWNER, [41]) == ()
    seconds[0] += 5 * 60
    assert store.reserve(OWNER, [41]) == (41,)
    assert store.lookup(OWNER, [41])[41].count == 0


def test_every_cover_can_use_cached_followers_without_widening_the_refresh_budget(
    tmp_path: Path,
) -> None:
    counts = FollowerCounts(tmp_path / "followers.sqlite", clock=lambda: 10)
    counts.record(OWNER, [(3000, "Saved alias", 999), (105, "Known105", 0)], 9)
    rows = [
        Cover(f"creator{i}", i, i, 1, 1, f"Creator{i}", "image", False, 1) for i in range(1, 106)
    ] + [Cover("saved alias", None, 106, 1, 1, "Saved alias", "image", False, 1)]
    seen: list[int] = []

    def send(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.url.params["input"])
        assert 1 <= len(payload) <= 12 and "user.getCreator" in request.url.path
        ids = [row["json"]["id"] for row in payload.values()]
        seen.extend(ids)
        return httpx.Response(
            200,
            json=[envelope({"id": i, "stats": {"followerCountAllTime": i}}).json() for i in ids],
        )

    context = Context(
        SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
    )
    tags, first = context.cover_features(rows, counts, read_tags=False)
    assert not tags
    assert len(seen) == MAX_WIRE_COVERS
    assert first[105] == 0 and first[106] == 999
    assert 105 not in seen and 3000 not in seen
    assert 104 not in first

    _, resumed = context.cover_features(rows, counts, read_tags=False)
    assert len(seen) == len(set(seen)) == 104
    assert resumed[104] == 104 and resumed[106] == 999
    assert len(resumed) == len(rows)


def test_legacy_alias_claims_require_a_matching_provider_creator(tmp_path: Path) -> None:
    counts = FollowerCounts(tmp_path / "followers.sqlite", clock=lambda: 10)
    names = ("Legacy Artist", "Conflicting Artist", "Unknown Artist")
    rows = [
        Cover(name.casefold(), None, i, 1, 1, name, "image", False, 1)
        for i, name in enumerate(names, 1)
    ]
    calls: list[str] = []

    def send(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.url.params["input"])
        assert "user.getCreator" in request.url.path
        received = [row["json"]["username"] for row in payload.values()]
        calls.extend(received)
        return httpx.Response(
            200,
            json=[
                envelope(
                    {"id": 100, "username": "LEGACY ARTIST", "stats": {"followerCountAllTime": 0}}
                ).json(),
                envelope(
                    {"id": 200, "username": "Not this artist", "stats": {"followerCountAllTime": 1}}
                ).json(),
                envelope(None).json(),
            ],
        )

    context = Context(
        SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
    )
    assert context.cover_features(rows, counts, read_tags=False)[1] == {1: 0}
    assert context.cover_features(rows, counts, read_tags=False)[1] == {1: 0}
    assert calls == list(names)
    assert counts.resolve(OWNER, names) == {"legacy artist": 100}
    assert counts.resolve(OWNER + 1, names) == {}


@pytest.mark.parametrize(
    ("status", "header", "wait"), [(429, None, 15), (429, "75", 75), (503, "75", 75)]
)
def test_provider_pacing_stops_the_name_fallback_and_preserves_reusable_evidence(
    tmp_path: Path,
    status: int,
    header: str | None,
    wait: float,
) -> None:
    counts = FollowerCounts(tmp_path / "followers.sqlite", clock=lambda: 10)
    counts.record(OWNER, [(3, "Known", 14)], 9)
    attempts: list[object] = []

    def send(request: httpx.Request) -> httpx.Response:
        batch = json.loads(request.url.params["input"])
        attempts.append([row["json"] for row in batch.values()])
        return httpx.Response(status, headers={"Retry-After": header} if header else None)

    context = Context(
        SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
    )
    rows = [
        Cover("numeric", 1, 1, 1, 1, "Numeric", "image", False, 1),
        Cover("legacy", None, 2, 1, 1, "Legacy", "image", False, 1),
        Cover("known", 3, 3, 1, 1, "Known", "image", False, 1),
    ]
    with pytest.raises(SocialError, match="provider-busy") as error:
        context.cover_features(rows, counts, read_tags=False)
    assert error.value.retry == wait and error.value.rate_limited == (status == 429)
    assert attempts == [[{"id": 1}]]
    assert counts.lookup(OWNER, [1, 2, 3])[3].count == 14
    assert not counts.lookup(OWNER + 1, [1, 2, 3])
