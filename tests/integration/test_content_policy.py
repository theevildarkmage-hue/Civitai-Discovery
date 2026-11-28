import json
import os
import stat
from contextlib import contextmanager
from datetime import date
from itertools import product
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.content_mirror import ContentMirror, TagCache
from discovery_core.content_policy import (
    EVIDENCE_TTL,
    ArtworkTags,
    Audience,
    ContentShape,
    Switches,
    normalize_controls,
)
from discovery_core.content_tag_store import TagEntry
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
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


def test_http_filter_switches_independently_control_actual_gallery_projection(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())
    archive = Archive(tmp_path / "archive.sqlite")
    day = date(2026, 1, 2)
    window = Window.on(day, "morning")
    creators = {21: 130, 30: 111, 31: 131, 35: 132, 36: 133}
    with archive.write() as db:
        db.executemany(
            UPSERT,
            (
                Artwork(
                    ident,
                    window.start_ms + ident,
                    f"Fixture {ident}",
                    creator_id=creator,
                    rating=1,
                    media_type="image",
                    availability="available",
                ).columns("fixture", 1)
                for ident, creator in creators.items()
            ),
        )
    mirror = ContentMirror(tmp_path, SocialGateway(credentials))
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    assert mirror.rules is not None
    mirror.accept_tags(
        OWNER,
        mirror.rules.generation,
        {
            21: ArtworkTags(),
            30: ArtworkTags(),
            31: ArtworkTags(frozenset({88})),
            35: ArtworkTags(),
        },
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            content=mirror,
        )

    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry, content=mirror
        ) as app,
        httpx.Client(
            base_url=app.url, headers={**app.headers, "Origin": app.url}, trust_env=False
        ) as api,
    ):
        catalog = api.get("/api/apps").json()
        choices = next(row for row in catalog["optional"] if row["id"] == "daily-gallery")
        assert api.put(
            "/api/apps",
            json={"op": "enable", "app": "daily-gallery", "permissions": choices["permissions"]},
        ).is_success
        for accounts, artwork, tags in product((False, True), repeat=3):
            summary = api.get("/api/settings").json()
            values = summary["values"]
            values.update(
                apply_account_filters=accounts,
                apply_artwork_filters=artwork,
                apply_tag_filters=tags,
            )
            assert api.put(
                "/api/settings", json={"revision": summary["revision"], "values": values}
            ).is_success
            assert api.get("/api/content-controls").json()["switches"] == {
                "accounts": accounts,
                "artwork": artwork,
                "tags": tags,
            }
            response = api.get(
                "/api/app-gallery", params={"app_id": "daily-gallery", "day": day.isoformat()}
            )
            assert response.is_success
            expected = (
                {35}
                | (set() if accounts else {30})
                | (set() if artwork else {21})
                | (set() if tags else {31, 36})
            )
            assert {card["id"] for card in response.json()["cards"]} == expected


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


def test_unknown_provider_controls_version_cannot_replace_verified_rules(tmp_path: Path) -> None:
    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path.endswith("getHidden")
        return envelope({**PAYLOAD, "__v": 3})

    mirror = ContentMirror(tmp_path, SocialGateway(credentials, httpx.MockTransport(provider)))
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    known = mirror.rules_path.read_bytes()
    with pytest.raises(ContentShape, match="unsupported-controls"):
        normalize_controls({**PAYLOAD, "__v": 3}, OWNER, "a" * 32, 10)
    with mirror.lifecycle():
        mirror.start(OWNER, "import", lambda: True)
        assert mirror.worker
        mirror.worker.join(timeout=4)
        assert not mirror.worker.is_alive()
        assert mirror.status(OWNER)["failed"] is True
    assert mirror.rules_path.read_bytes() == known
    audience, _ = mirror.audience(OWNER, Switches(), 2)
    assert not audience.allows(21, 130, "Known creator")


def test_expired_empty_tag_evidence_does_not_authorize_artwork() -> None:
    rules = normalize_controls(PAYLOAD, OWNER, "a" * 32, 100)
    evidence = {
        101: ArtworkTags(observed=100),
        102: ArtworkTags(observed=101),
        103: ArtworkTags(observed=101 + EVIDENCE_TTL),
        104: ArtworkTags(),
    }
    audience = Audience.from_rules(rules, Switches(), 2, evidence, now=100 + EVIDENCE_TTL)
    assert [audience.allows(item, 130, "Safe") for item in evidence] == [False, True, False, False]
    assert audience.can_check(101)
    assert not audience.can_check(102)


def test_inactive_hidden_creator_does_not_hide_an_artwork() -> None:
    payload = {**PAYLOAD, "hiddenUsers": [{"id": 111, "username": "Quiet User", "hidden": False}]}
    rules = normalize_controls(payload, OWNER, "a" * 32, 10)
    active = Audience.from_rules(rules, Switches(), 2, {30: ArtworkTags()})
    assert active.allows(30, 111, "Quiet User")
    assert not active.allows(30, 112, "Another Creator")
    assert not active.allows(30, 130, "Private Creator")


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


@pytest.mark.parametrize("total", [12_240, 30_000])
def test_one_tag_request_finishes_large_window_without_eviction_or_repeat(
    tmp_path: Path, total: int
) -> None:
    class FixtureClockEvent(Event):
        def wait(self, timeout: float | None = None) -> bool:
            # Compress only the real provider spacing and inter-pass wait.
            assert timeout in (0.15, 3.0)
            return self.is_set()

    calls: list[int] = []

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("tag.getVotableTags")
        values = json.loads(request.url.params["input"])
        assert 0 < len(values) <= 12
        ids = [entry["json"]["id"] for entry in values.values()]
        calls.extend(ids)
        return httpx.Response(200, json=[{"result": {"data": {"json": []}}} for _ in ids])

    archive = Archive(tmp_path / "archive.sqlite")
    gallery = ArchiveGallery(archive)
    day = date(2026, 1, 2)
    opening = Window.on(day, "morning").start_ms
    with archive.write() as db:
        db.executemany(
            UPSERT,
            (
                Artwork(
                    ident,
                    opening + ident,
                    "Synthetic creator",
                    creator_id=130,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("synthetic", 1)
                for ident in range(100, total + 100)
            ),
        )
    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    mirror = ContentMirror(tmp_path, wire)
    mirror.stop = FixtureClockEvent()
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)

    def outstanding(attempted: set[int]) -> tuple[int, ...]:
        audience = mirror.audience(OWNER, Switches(), 2)[0]
        return gallery.unchecked_tags(
            GalleryWindow(day, "all", audience=audience), ["PG"], attempted
        )

    with mirror.lifecycle():
        mirror.start(OWNER, "tags", lambda: True, outstanding(set()), outstanding)
        assert mirror.worker is not None
        mirror.worker.join(timeout=45)
        assert not mirror.worker.is_alive()
        assert mirror.status(OWNER)["failed"] is False
        assert not outstanding(set())
    assert len(calls) == total
    assert set(calls) == set(range(100, total + 100))
    reopened = ContentMirror(tmp_path, wire)
    audience = reopened.audience(OWNER, Switches(), 2)[0]
    assert all(audience.allows(ident, 130, "Safe") for ident in calls)
    assert not audience.allows(total + 100, 130, "Safe")
    assert not reopened.audience(OWNER + 1, Switches(), 2)[0].allows(100, 130, "Safe")
    reopened.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    assert not reopened.audience(OWNER, Switches(), 2)[0].allows(100, 130, "Safe")
    assert (
        not ContentMirror(tmp_path, wire).audience(OWNER, Switches(), 2)[0].allows(100, 130, "Safe")
    )


@pytest.mark.parametrize("damage_while_running", [False, True])
def test_damaged_tag_evidence_is_quarantined_and_rebuilt_without_opening_unknown_rows(
    tmp_path: Path,
    damage_while_running: bool,
) -> None:
    requests: list[int] = []

    def provider(request: httpx.Request) -> httpx.Response:
        values = json.loads(request.url.params["input"])
        requests.extend(entry["json"]["id"] for entry in values.values())
        return httpx.Response(200, json=[{"result": {"data": {"json": []}}} for _ in values])

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    mirror = ContentMirror(tmp_path, wire)
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    damaged = b"synthetic non-database"
    mirror.tags_path.write_bytes(damaged)
    if not damage_while_running:
        mirror = ContentMirror(tmp_path, wire)
    assert not mirror.audience(OWNER, Switches(), 2)[0].allows(103, 130, "Safe")
    assert not requests
    with mirror.lifecycle():
        mirror.start(OWNER, "tags", lambda: True, (103,))
        assert mirror.worker is not None
        mirror.worker.join(timeout=5)
        assert not mirror.worker.is_alive()
        assert mirror.status(OWNER)["failed"] is False
    assert requests == [103]
    preserved = list(tmp_path.glob("retained-content-tags-*/content-tags.sqlite"))
    assert len(preserved) == 1 and preserved[0].read_bytes() == damaged
    reopened = ContentMirror(tmp_path, wire).audience(OWNER, Switches(), 2)[0]
    assert reopened.allows(103, 130, "Safe") and not reopened.allows(104, 130, "Safe")


def test_tag_progress_distinguishes_unavailable_evidence_from_checked_exclusions(
    tmp_path: Path,
) -> None:
    def provider(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"result": {"data": {"json": None}}},
                {"result": {"data": {"json": [{"id": 88, "name": "Private Topic"}]}}},
                {"result": {"data": {"json": []}}},
            ],
        )

    mirror = ContentMirror(tmp_path, SocialGateway(credentials, httpx.MockTransport(provider)))
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    with mirror.lifecycle():
        mirror.start(OWNER, "tags", lambda: True, (103, 104, 105))
        assert mirror.worker is not None
        mirror.worker.join(timeout=5)
        assert not mirror.worker.is_alive()
    summary = mirror.status(OWNER)
    assert summary["tagsUnavailable"] == 1 and summary["tagsExcluded"] == 1
    assert mirror.status(OWNER + 1)["tagsUnavailable"] is None
    audience = mirror.audience(OWNER, Switches(), 2)[0]
    assert not audience.allows(103, 130, "Unknown")
    assert not audience.allows(104, 130, "Excluded")
    assert audience.allows(105, 130, "Clear")


def test_legacy_tag_migration_does_not_extend_old_evidence(tmp_path: Path) -> None:
    import time

    wire = SocialGateway(credentials)
    mirror = ContentMirror(tmp_path, wire)
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    assert mirror.rules is not None
    now = int(time.time())
    legacy = TagCache(
        owner=OWNER,
        rules=mirror.rules.generation,
        entries={
            30: TagEntry(ids=frozenset(), names=frozenset(), observed=now - 10),
            31: TagEntry(ids=frozenset(), names=frozenset(), observed=now - 86_401),
        },
    )
    prior = legacy.model_dump_json().encode()
    mirror.legacy_tags_path.write_bytes(prior)
    updated = ContentMirror(tmp_path, wire)
    assert updated.legacy_tags_path.read_bytes() == prior
    assert updated.tags_path.is_file()
    for current in (updated, ContentMirror(tmp_path, wire)):
        evidence = current.audience(OWNER, Switches(), 2)[0]
        assert evidence.known(30) == ArtworkTags(observed=now - 10)
        assert not evidence.allows(31, 130, "Safe")


def test_legacy_tag_migration_preserves_more_than_one_small_batch(tmp_path: Path) -> None:
    import time

    gateway = SocialGateway(credentials)
    mirror = ContentMirror(tmp_path, gateway)
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)
    assert mirror.rules is not None
    observed = int(time.time()) - 5
    fixture = {
        "owner": OWNER,
        "rules": mirror.rules.generation,
        "entries": {
            str(item): {"ids": [], "names": [], "observed": observed} for item in range(101, 231)
        },
    }
    data = json.dumps(fixture)
    mirror.legacy_tags_path.write_text(data, encoding="utf-8")
    reopened = ContentMirror(tmp_path, gateway)
    audience, _ = reopened.audience(OWNER, Switches(), 2)
    assert all(audience.allows(item, 130, "Safe") for item in range(101, 231))
    assert not audience.allows(231, 130, "Safe")
    assert reopened.legacy_tags_path.read_text(encoding="utf-8") == data


def test_tag_campaign_revalidates_before_accepting_wire_results(
    tmp_path: Path,
) -> None:
    permitted = True

    def provider(_: httpx.Request) -> httpx.Response:
        nonlocal permitted
        permitted = False
        return httpx.Response(200, json=[{"result": {"data": {"json": []}}}])

    mirror = ContentMirror(tmp_path, SocialGateway(credentials, httpx.MockTransport(provider)))
    mirror.import_snapshot(OWNER, lambda: True, lambda: PAYLOAD)

    def next_tags(_: set[int]) -> tuple[int, ...]:
        pytest.fail("A retired tag campaign requested another batch.")

    with mirror.lifecycle():
        mirror.start(OWNER, "tags", lambda: permitted, (30,), next_tags)
        assert mirror.worker is not None
        mirror.worker.join(timeout=4)
        assert not mirror.worker.is_alive()
        assert mirror.status(OWNER)["failed"] is True
        assert not mirror.audience(OWNER, Switches(), 2)[0].allows(30, 130, "Safe")
    assert not mirror.tags_path.exists()
