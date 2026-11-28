import json
import time
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from typing import Final

import httpx
import pytest
from discovery_core.archive_gallery import Cover
from discovery_core.recommendation_tags import RECHECK, RecommendationTags
from discovery_core.recommendations import MAX_WIRE_COVERS, Context, TagCoverage
from discovery_core.social_gateway import OptionalTrait, SocialError, SocialGateway
from social_fixture import OWNER, credentials, envelope

PROCEDURE: Final = "tag.getVotableTags"


def missing(path: str = PROCEDURE, status: int = 404) -> dict[str, object]:
    return {"error": {"json": {"data": {"code": "NOT_FOUND", "httpStatus": status, "path": path}}}}


def test_typed_missing_does_not_overwrite_previous_known_recommendation_tags(
    tmp_path: Path,
) -> None:
    seconds = [50_000]
    store = RecommendationTags(tmp_path / "tags.sqlite", lambda: seconds[0])
    assert store.record(OWNER, 0, {41: frozenset({"portrait"}), 42: frozenset()})
    seconds[0] += 1
    assert store.record(OWNER, 0, {41: None, 42: None, 43: None})
    assert RecommendationTags(tmp_path / "tags.sqlite", lambda: seconds[0]).lookup(
        OWNER, (41, 42, 43)
    ) == {41: frozenset({"portrait"}), 42: frozenset(), 43: None}


def test_exact_optional_wire_can_keep_mixed_404_without_accepting_proxy_error() -> None:
    tag = [{"name": "Luminous"}]
    result: object = [envelope(tag).json(), missing(), envelope([]).json()]
    code = 404

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        return httpx.Response(code, json=result)

    gateway = SocialGateway(credentials, httpx.MockTransport(upstream))

    def read() -> list[object]:
        return gateway.trait_batch(
            PROCEDURE,
            (1, 2, 3),
            OWNER,
            Event(),
            time.monotonic() + 4,
            lambda: True,
            typed_missing=True,
        )

    assert read() == [tag, OptionalTrait.MISSING, []]
    for invalid in (
        [],
        [envelope([]).json()] * 3,
        [missing("image.get")] * 3,
        [missing(status=403)] * 3,
    ):
        result = invalid
        with pytest.raises(SocialError):
            read()
    result = [missing(), envelope(None).json(), envelope([]).json()]
    with pytest.raises(SocialError):
        read()
    result = [missing()] * 3
    for status in (401, 403, 429, 503):
        code = status
        with pytest.raises(SocialError):
            read()


def test_committed_batches_resume_after_outage_restart_expiry_and_owner_switch(
    tmp_path: Path,
) -> None:
    now = [10_000.0]
    store = RecommendationTags(tmp_path / "tags.sqlite", lambda: now[0])
    covers = [Cover(str(i), i, i, 1, 0, str(i), "image", False, 0) for i in range(1, 25)]
    requests: list[tuple[int, ...]] = []
    failure = [True]
    allowed = [True]
    seen: list[TagCoverage] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        ids = tuple(item["json"]["id"] for item in json.loads(request.url.params["input"]).values())
        requests.append(ids)
        if ids[0] == 13 and failure[0]:
            return httpx.Response(503)
        if 2 in ids and now[0] < 10_000 + RECHECK:
            return httpx.Response(
                404,
                json=[
                    missing()
                    if i == 2
                    else envelope([{"name": "Luminous"}] if i == 1 else []).json()
                    for i in ids
                ],
            )
        return httpx.Response(200, json=[envelope([]).json() for _ in ids])

    gate = SocialGateway(credentials, httpx.MockTransport(upstream))
    current = Context(gate, OWNER, Event(), lambda: allowed[0])
    with pytest.raises(SocialError, match="provider-busy"):
        current.cover_tags(covers, store, seen.append)
    assert seen[-1] == {"total": 24, "analyzed": 11, "unavailable": 1, "pending": 12}
    store = RecommendationTags(tmp_path / "tags.sqlite", lambda: now[0])
    assert store.lookup(OWNER + 1, (1, 2, 3)) == {}
    assert store.lookup(OWNER, (1, 2, 3)) == {1: frozenset({"luminous"}), 2: None, 3: frozenset()}
    failure[0] = False
    refreshed = current.cover_tags(covers, store, seen.append)
    assert requests[-1] == tuple(range(13, 25))
    assert refreshed[1] == frozenset({"luminous"}) and 2 not in refreshed
    assert seen[-1] == {"total": 24, "analyzed": 23, "unavailable": 1, "pending": 0}
    now[0] += RECHECK
    assert current.cover_tags(covers, store, seen.append)[2] == frozenset()
    assert requests[-1] == (2,)
    assert seen[-1] == {"total": 24, "analyzed": 24, "unavailable": 0, "pending": 0}
    assert store.record(OWNER + 1, 0, {1: frozenset()})
    before = store.generation(OWNER)
    store.erase(OWNER)
    assert not store.record(OWNER, before, {1: frozenset()})
    assert not store.lookup(OWNER, (1, 2, 3))
    assert store.lookup(OWNER + 1, (1,)) == {1: frozenset()}


def test_resume_advances_past_first_provider_budget(tmp_path: Path) -> None:
    store = RecommendationTags(tmp_path / "tags.sqlite")
    covers = [Cover(str(i), i, i, 1, 0, str(i), "image", False, 0) for i in range(1, 101)]
    calls: list[int] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        rows = tuple(row["json"]["id"] for row in json.loads(request.url.params["input"]).values())
        calls.extend(rows)
        return httpx.Response(200, json=[envelope([]).json() for _ in rows])

    current = Context(
        SocialGateway(credentials, httpx.MockTransport(upstream)), OWNER, Event(), lambda: True
    )
    progress: list[TagCoverage] = []
    assert len(current.cover_tags(covers, store, progress.append)) == MAX_WIRE_COVERS
    assert progress[-1]["pending"] == 100 - MAX_WIRE_COVERS
    assert len(current.cover_tags(covers, store, progress.append)) == 100
    assert progress[-1]["pending"] == 0 and calls == list(range(1, 101))


def test_held_provider_response_cannot_record_under_a_retired_owner(tmp_path: Path) -> None:
    store = RecommendationTags(tmp_path / "tags.sqlite")
    active = [OWNER]

    def wire(_: httpx.Request) -> httpx.Response:
        active[0] = OWNER + 1
        return httpx.Response(200, json=[envelope([{"name": "Late"}]).json()])

    def scoped_credential() -> tuple[int, str]:
        return active[0], credentials()[1]

    gateway = SocialGateway(scoped_credential, httpx.MockTransport(wire))
    old = Context(gateway, OWNER, Event(), lambda: True)
    work = Cover("captured", 7, 1, 1, 0, "Captured", "image", False, 0)
    reports: list[TagCoverage] = []
    with pytest.raises(SocialError, match="account-unavailable"):
        old.cover_tags([work], store, reports.append)
    assert reports[-1]["pending"] == 1
    assert store.lookup(OWNER, (1,)) == store.lookup(OWNER + 1, (1,)) == {}


def test_model_budget_resumes_across_restart_and_keeps_known_empty(tmp_path: Path) -> None:
    path = tmp_path / "ranking.sqlite"
    now = [10_000.0]
    targets = tuple(range(1, 311))
    fetched: list[int] = []

    def wire(request: httpx.Request) -> httpx.Response:
        assert all(
            name == "image.getResources" for name in request.url.path.split("/")[-1].split(",")
        )
        ids = [entry["json"]["id"] for entry in json.loads(request.url.params["input"]).values()]
        assert 1 <= len(ids) <= 12
        fetched.extend(ids)
        return httpx.Response(
            200,
            json=[
                envelope(
                    [{"imageId": ident, "detected": True, "modelVersionId": 9}] if ident % 2 else []
                ).json()
                for ident in ids
            ],
        )

    gateway = SocialGateway(credentials, httpx.MockTransport(wire))
    for total in (96, 192, 288, 310, 310):
        store = RecommendationTags(path, lambda: now[0])
        context = Context(gateway, OWNER, Event(), lambda: True)
        known = context.cover_resources(targets, store, nullcontext)
        assert fetched == list(targets[:total])
        assert len(known) == total and known[1] == (9,) and known[2] == ()
        assert not store.lookup_models(OWNER + 1, targets)

    now[0] += RECHECK
    assert not store.lookup_models(OWNER, targets)
    generation = store.generation(OWNER)
    store.erase(OWNER)
    assert not store.record_models(OWNER, generation, {1: (9,)})
