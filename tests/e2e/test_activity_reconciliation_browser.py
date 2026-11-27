import json
import re
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import LEVELS
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.profile_reacted_tags import Observation, ProfileReactionTags
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import REFRESH_AGE, SocialSnapshots
from discovery_core.state import SettingsStore
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


def test_reacted_tag_membership_replaces_an_overlapped_work_observation(tmp_path: Path) -> None:
    index = ProfileReactionTags(tmp_path / "owner-reactions.sqlite3")
    rating = LEVELS["PG"]
    initial = index.begin(OWNER, rating, "a" * 32)
    known = frozenset({"luminous"})
    state = index.append(initial, [Observation(1, frozenset({"Heart"}), known)], 22)
    state = index.append(
        state,
        [
            Observation(1, frozenset({"Dislike"}), None),
            Observation(2, frozenset({"Laugh"}), known),
        ],
        None,
    )
    summary = index.summary(state)
    assert summary.complete and summary.works == 2 and summary.tagged == 2
    assert summary.recent_reactions == {"Dislike": 1, "Laugh": 1}
    assert index.ranking_tally(OWNER + 1, rating, initial.generation) is None
    tally = index.ranking_tally(OWNER, rating, initial.generation)
    assert tally is not None and tally.total == pytest.approx(0.8) and not tally.partial


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_scheduled_profile_reconciles_complete_activity_but_not_an_outage(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    clock = [1_800_000_000]
    generation = [0]
    unavailable = [False]
    requests: list[tuple[int, int | None]] = []
    idle_tick = Event()

    def work(artwork: int, reaction: str) -> dict[str, object]:
        return {
            "id": artwork,
            "user": {"id": 600 + artwork, "username": f"Sample Creator {artwork}"},
            "reactions": [{"userId": OWNER, "reaction": reaction}],
        }

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([501] if not generation[0] else [502, 503])
        assert request.url.path.endswith("image.getInfinite")
        query = json.loads(request.url.params["input"])["json"]
        assert "include" not in query and "reactions" in query
        cursor = query.get("cursor")
        requests.append((generation[0], cursor))
        if not generation[0]:
            rows = (
                [work(1, "Heart"), work(2, "Like")]
                if cursor is None
                else [work(1, "Dislike"), work(3, "Laugh")]
            )
        else:
            if cursor is not None and unavailable[0]:
                return httpx.Response(503)
            rows = (
                [work(3, "Dislike")] if cursor is None else [work(3, "Dislike"), work(4, "Heart")]
            )
        return envelope({"items": rows, "nextCursor": 73 if cursor is None else None})

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    social = SocialSnapshots(tmp_path / "social.json", wire, lambda: clock[0])
    features = ProfileFeatures(wire)
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    manifest = tmp_path / "modules/my-profile/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/my-profile/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        modules = ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=social,
            profile_features=features,
        )

        def tick() -> None:
            modules.schedule_profile(lambda: OWNER)
            idle_tick.set()

        data.idle_tick = tick
        return modules

    def wake() -> None:
        idle_tick.clear()
        data.wake.set()
        assert idle_tick.wait(4)

    def finish() -> None:
        assert social.worker is not None
        social.worker.join(timeout=5)
        assert not social.worker.is_alive()

    shots = Path("artifacts/foundation/activity-reconciliation/captures")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        social.running(),
        features.lifecycle(),
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry, data=data
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        consent = page.get_by_role("checkbox", name="Automatically refresh Civitai activity")
        expect(consent).not_to_be_checked()
        wake()
        assert not requests
        consent.check()
        expect(consent).to_be_checked()
        clock[0] += 10
        wake()
        finish()
        page.reload()
        expect(page.locator(".profile-metrics dd").first).to_have_text("3")
        first, _ = social.read(OWNER)
        assert first is not None and first.reactions == {"Dislike": 1, "Laugh": 1, "Like": 1}
        creators = tuple((ident, "fixture") for ident in range(601, 605))
        assert first.affinities(creators) == {(602, "fixture"): 1, (603, "fixture"): 1}
        assert first.followed == {501}
        assert requests == [(0, None), (0, 73)]
        page.screenshot(path=shots / f"first-{width}.png", full_page=True)

        clock[0] += REFRESH_AGE
        generation[0] = 1
        unavailable[0] = True
        wake()
        finish()
        assert social.read(OWNER)[0] == first
        assert requests[-2:] == [(1, None), (1, 73)]
        page.reload()
        expect(page.locator(".profile-metrics dd").first).to_have_text("3")
        expect(
            page.locator(".reaction-mix").get_by_text(re.compile(r"^Like · 1 ·"))
        ).to_be_visible()
        page.screenshot(path=shots / f"kept-{width}.png", full_page=True)

        clock[0] += 61
        unavailable[0] = False
        wake()
        finish()
        page.reload()
        expect(page.locator(".profile-metrics dd").first).to_have_text("2")
        expect(
            page.locator(".reaction-mix").get_by_text(re.compile(r"^Heart · 1 ·"))
        ).to_be_visible()
        assert requests == [(0, None), (0, 73), (1, None), (1, 73), (1, 73)]
        latest, _ = social.read(OWNER)
        assert latest is not None and latest.generation != first.generation
        assert latest.reactions == {"Heart": 1, "Dislike": 1}
        assert latest.affinities(creators) == {(604, "fixture"): 1}
        assert latest.followed == {502, 503}
        assert social.read(OWNER + 1)[0] is None and not errors
        page.screenshot(path=shots / f"reconciled-{width}.png", full_page=True)
        browser.close()
