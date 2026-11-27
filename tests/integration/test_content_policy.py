import os
import stat
from pathlib import Path

import httpx
import pytest
from discovery_core.content_mirror import ContentMirror
from discovery_core.content_policy import (
    ArtworkTags,
    Audience,
    ContentShape,
    Switches,
    normalize_controls,
)
from discovery_core.social_gateway import SocialGateway
from social_fixture import OWNER, credentials, envelope

PAYLOAD = {
    "__v": 2,
    "hiddenUsers": [{"id": 111, "username": "Quiet User"}],
    "blockedUsers": [{"id": 112}],
    "blockedByUsers": [{"id": 113, "username": "Private Creator"}],
    "hiddenImages": [21, {"id": 29, "hidden": False}],
    "hiddenImagesImplicit": [
        {"id": 22, "tagId": 88},
        {"id": 23, "tagId": 89},
        {"id": 24, "tagId": 90},
        {"id": 25},
        {"id": 26, "tagId": "corrupt"},
    ],
    "hiddenTags": [
        {"id": 88, "name": "Private Topic"},
        {"id": 89, "name": "Rating Gate", "nsfwLevel": 16, "hidden": False},
    ],
}


def test_switches_keep_unknown_and_higher_rating_exclusions() -> None:
    rules = normalize_controls(PAYLOAD, OWNER, "a" * 32, 10)
    evidence = {
        30: ArtworkTags(),
        31: ArtworkTags(frozenset({88})),
        32: ArtworkTags(
            names=frozenset({"private topic"}),
        ),
    }
    active = Audience.from_rules(rules, Switches(), 2, evidence)
    assert not active.allows(30, 111, "Different")
    assert not active.allows(30, 123, "PRIVATE CREATOR")
    assert not active.allows(30, None, "No confirmation")
    assert active.allows(30, 130, "Known OK")
    assert not active.allows(31, 130, "Known OK")
    assert not active.allows(32, 130, "Known OK")
    assert not active.allows(33, 130, "No tags yet")
    assert active.allows(33, 130, "No tags yet", skip_tags=True)

    paused = Audience.from_rules(rules, Switches(False, False, False), 2, evidence)
    assert paused.allows(21, 111, "Quiet User")
    assert paused.allows(22, 111, "Quiet User")
    assert paused.allows(29, 111, "Quiet User")
    assert all(not paused.allows(ident, 111, "Quiet User") for ident in (23, 24, 25, 26))
    tag_only = Audience.from_rules(rules, Switches(False, False, True), 2, evidence)
    assert 21 not in tag_only.exclusions and 22 in tag_only.exclusions
    direct_only = Audience.from_rules(rules, Switches(False, True, False), 2, evidence)
    assert 21 in direct_only.exclusions and 22 not in direct_only.exclusions
    with pytest.raises(ContentShape):
        normalize_controls({**PAYLOAD, "blockedByUsers": None}, OWNER, "a" * 32, 10)


def test_mirror_persists_empty_evidence_and_preserves_rules_on_denial(tmp_path: Path) -> None:
    fail = [False]
    calls: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert request.method == "GET" and "cookie" not in request.headers
        if fail[0]:
            return httpx.Response(403)
        if request.url.path.endswith("getHidden"):
            return envelope(PAYLOAD)
        return httpx.Response(200, json=[{"result": {"data": {"json": []}}}])

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    mirror = ContentMirror(tmp_path, wire)
    with mirror.lifecycle():
        assert mirror.audience(OWNER, Switches(), 2)[0].allows(30, 130, "Safe")
        mirror.start(OWNER, "import", lambda: True)
        assert mirror.worker
        mirror.worker.join(timeout=4)
        prior = mirror.rules
        assert prior is not None and prior.owner == OWNER
        assert not mirror.audience(OWNER, Switches(), 2)[0].allows(30, 130, "Safe")
        mirror.retry_at = 0
        mirror.start(OWNER, "tags", lambda: True, [30])
        assert mirror.worker
        mirror.worker.join(timeout=4)
        assert mirror.audience(OWNER, Switches(), 2)[0].allows(30, 130, "Safe")
        assert not mirror.audience(OWNER + 1, Switches(), 2)[0].allows(30, 130, "Safe")
        fail[0] = True
        mirror.retry_at = 0
        mirror.start(OWNER, "import", lambda: True)
        assert mirror.worker
        mirror.worker.join(timeout=4)
        assert mirror.rules == prior and mirror.status(OWNER)["failed"] is True
    reopened = ContentMirror(tmp_path, wire)
    assert reopened.rules == prior and reopened.audience(OWNER, Switches(), 2)[0].allows(
        30, 130, "Safe"
    )
    assert len(calls) == 3
    reopened.rules_path.write_text('{"broken":true}', encoding="utf-8")
    assert (
        not ContentMirror(tmp_path, wire).audience(OWNER, Switches(), 2)[0].allows(30, 130, "Safe")
    )


def test_account_control_summary_distinguishes_stale_and_unavailable_rules(tmp_path: Path) -> None:
    wire = SocialGateway(credentials)
    empty = ContentMirror(tmp_path, wire)
    assert empty.status(OWNER)["importState"] == "never"
    assert empty.status(OWNER)["counts"] is None
    stale = normalize_controls(PAYLOAD, OWNER, "a" * 32, 10)
    empty.rules_path.write_text(stale.model_dump_json(), encoding="utf-8")
    saved = ContentMirror(tmp_path, wire)
    assert saved.status(OWNER)["importState"] == "stale"
    assert saved.status(OWNER)["counts"] == {"creators": 3, "tags": 1, "artwork": 6}
    assert saved.status(OWNER + 1)["importState"] == "unavailable"
    assert saved.status(OWNER + 1)["counts"] is None
    assert not saved.audience(OWNER, Switches(), 2)[0].allows(21, 130, "Safe")


def test_mirror_reopens_three_independent_controls_without_provider_or_foreign_access(
    tmp_path: Path,
) -> None:
    def offline(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Reading a saved mirror must not call a provider.")

    wire = SocialGateway(credentials, httpx.MockTransport(offline))
    mirror = ContentMirror(tmp_path, wire)
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    assert mirror.rules is not None
    mirror.accept_tags(
        OWNER,
        mirror.rules.generation,
        {30: ArtworkTags(), 31: ArtworkTags(ids=frozenset({88})), 21: ArtworkTags()},
    )

    reopened = ContentMirror(tmp_path, wire)
    if os.name != "nt":
        for path in (reopened.rules_path, reopened.tags_path):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    samples = ((30, 111, "Hidden"), (21, 130, "Safe"), (31, 130, "Safe"))
    for switches, expected in (
        (Switches(), (False, False, False)),
        (Switches(False, True, True), (True, False, False)),
        (Switches(True, False, True), (False, True, False)),
        (Switches(True, True, False), (False, False, True)),
    ):
        audience, _ = reopened.audience(OWNER, switches, 2)
        assert tuple(audience.allows(*item) for item in samples) == expected
        foreign, _ = reopened.audience(OWNER + 1, switches, 2)
        assert foreign.rules is None and all(not foreign.allows(*item) for item in samples)


def test_verified_rating_is_exact_owner_bound_and_cannot_be_paused(tmp_path: Path) -> None:
    wire = SocialGateway(credentials)
    mirror = ContentMirror(tmp_path, wire)
    mirror.accept_rating(OWNER, 74, 4)
    mirror.accept_rating(OWNER + 1, 83, 16)
    with pytest.raises(ContentShape):
        mirror.accept_rating(OWNER, 74, 3)
    reopened = ContentMirror(tmp_path, wire)
    paused = Switches(False, False, False)
    latest = frozenset({1, 8})
    me, _ = reopened.audience(OWNER, paused, 8, ratings=latest)
    other, _ = reopened.audience(OWNER + 1, paused, 8, ratings=latest)
    assert not me.allows(74, 130, "Safe", skip_tags=True)
    assert me.allows(83, 130, "Safe")
    assert other.allows(74, 130, "Safe")
    assert not other.allows(83, 130, "Safe")
    changed, _ = reopened.audience(OWNER, paused, 8, ratings=latest | {4})
    assert changed.allows(74, 130, "Safe")
