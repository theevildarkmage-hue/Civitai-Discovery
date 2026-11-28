import json
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.state import SettingsStore
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope, reacted_work


@pytest.mark.parametrize(
    ("width", "height", "theme", "app_id"),
    [
        (1440, 900, "dark", "my-profile"),
        (768, 1024, "light", "my-profile"),
        (768, 1024, "light", "profile-fixture"),
    ],
)
def test_stoppable_automatic_profile_import_keeps_saved_activity_and_resumes(
    tmp_path: Path, width: int, height: int, theme: str, app_id: str
) -> None:
    clock = [1_800_000_000]
    browser_owner = [OWNER]
    connecting = [True]
    second_page = Event()
    release = Event()
    recent_sample = Event()
    release_recent = Event()
    idle_tick = Event()
    cursors: list[int | None] = []
    analysis_reads: list[str] = []

    def grant() -> tuple[int, str] | None:
        return (browser_owner[0], credentials()[1]) if connecting[0] else None

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        assert "cookie" not in request.headers
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([452])
        query = json.loads(request.url.params["input"])["json"]
        if "include" in query:
            if "reactions" in query:
                analysis_reads.append("reaction")
                rows = [{**reacted_work(10), "tags": [{"name": "Luminous"}]}]
            elif "userId" in query:
                assert query["userId"] == OWNER
                analysis_reads.append("recent")
                if not recent_sample.is_set():
                    recent_sample.set()
                    assert release_recent.wait(10)
                rows = [{"id": 18, "user": {"id": OWNER}, "tags": [{"name": "Luminous"}]}]
            else:
                analysis_reads.append("baseline")
                rows = [{"id": 20, "tags": [{"name": "Other"}]}]
            return envelope({"items": rows, "nextCursor": None})
        assert query["limit"] == 100
        cursor = query.get("cursor")
        cursors.append(cursor)
        if cursor is None:
            return envelope({"items": [reacted_work(1)], "nextCursor": 73})
        assert cursor == 73
        if not second_page.is_set():
            second_page.set()
            assert release.wait(13), "The browser did not cancel the active request"
        return envelope({"items": [reacted_work(2), reacted_work(3)], "nextCursor": None})

    wire = SocialGateway(grant, httpx.MockTransport(provider))
    snapshot_path = tmp_path / "social.json"
    original = SocialSnapshot(
        owner=OWNER,
        generation="b" * 32,
        completed=clock[0] - 7 * 86400 - 1,
        followed=frozenset({452}),
        reacted=frozenset({451}),
        names=frozenset({"saved creator"}),
        works=8,
        reactions={"Heart": 8},
    )
    snapshot_path.write_text(original.model_dump_json(), encoding="utf-8")
    snapshots = SocialSnapshots(snapshot_path, wire, lambda: clock[0])
    features = ProfileFeatures(wire)
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    manifest = tmp_path / "modules" / app_id / "app.json"
    manifest.parent.mkdir(parents=True)
    spec = json.loads(Path("modules/my-profile/app.json").read_bytes())
    manifest.write_text(json.dumps({**spec, "id": app_id}), encoding="utf-8")

    def registry(services: LocalServices) -> ModuleRegistry:
        modules = ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=snapshots,
            profile_features=features,
        )

        def tick() -> None:
            modules.schedule_profile(lambda: browser_owner[0] if connecting[0] else None)
            idle_tick.set()

        data.idle_tick = tick
        return modules

    def wake_scheduler() -> None:
        idle_tick.clear()
        data.wake.set()
        assert idle_tick.wait(3)

    with (
        snapshots.running(),
        features.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: browser_owner[0],
            module_factory=registry,
            data=data,
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="light" if theme == "light" else "dark",
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        unexpected: list[int] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response",
            lambda response: unexpected.append(response.status) if not response.ok else None,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        option = page.get_by_role("checkbox", name="Automatically refresh Civitai activity")
        reset = page.get_by_role("button", name="Delete local discovery data")
        if app_id == "my-profile":
            expect(reset).to_be_visible()
        else:
            expect(reset).to_have_count(0)
        expect(option).not_to_be_checked()
        wake_scheduler()
        assert not cursors
        option.check()
        expect(option).to_be_checked()
        wake_scheduler()
        assert not cursors
        clock[0] += 10
        connecting[0] = False
        wake_scheduler()
        assert not cursors
        connecting[0] = True
        wake_scheduler()
        try:
            assert second_page.wait(4)
            stop = page.get_by_role("button", name="Stop import")
            expect(stop).to_be_visible(timeout=9000)
            expect(
                page.get_by_text("1 reacted work and 1 follow read", exact=False)
            ).to_be_visible()
            expect(page.locator(".profile-metrics dd").first).to_have_text("8")
            shots = Path("artifacts/foundation/profile-import") / app_id
            shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=shots / f"running-{theme}-{width}.png")
            stop.click()
            expect(page.get_by_text("Stopping the Civitai import", exact=False)).to_be_visible()
            expect(option).not_to_be_checked()
        finally:
            release.set()
        assert snapshots.worker is not None
        snapshots.worker.join(4)
        assert not snapshots.worker.is_alive() and snapshots.read(OWNER)[0] == original
        assert cursors == [None, 73]
        page.reload()
        resume = page.get_by_role("button", name="Resume Civitai import")
        expect(resume).to_be_visible()
        expect(option).not_to_be_checked()
        page.screenshot(path=shots / f"paused-{theme}-{width}.png")
        browser_owner[0] += 1
        page.reload()
        expect(page.get_by_role("button", name="Import Civitai activity")).to_be_visible()
        expect(resume).to_have_count(0)
        expect(page.get_by_role("heading", name="Reaction mix")).to_have_count(0)
        wake_scheduler()
        assert cursors == [None, 73]
        browser_owner[0] = OWNER
        page.reload()
        resume.click()
        expect(page.locator(".profile-metrics dd").first).to_have_text("3")
        expect(resume).to_have_count(0)
        assert cursors == [None, 73, 73]
        page.screenshot(path=shots / f"resumed-{theme}-{width}.png")
        page.get_by_role("button", name="Analyze recent work and tags").click()
        try:
            assert recent_sample.wait(6)
            expect(page.get_by_text("Reading recent published work.")).to_be_visible()
            page.get_by_role("button", name="Stop analysis").click()
            expect(page.get_by_text("Stopping analysis.")).to_be_visible()
        finally:
            release_recent.set()
        expect(page.get_by_text("Analysis stopped. No new results were saved.")).to_be_visible()
        assert analysis_reads == ["reaction", "recent"] and features.current is None
        page.get_by_role("button", name="Resume analysis").click()
        expect(page.get_by_text("1 recent work · 1 tagged reaction", exact=False)).to_be_visible()
        assert analysis_reads == ["reaction", "recent", "recent", "baseline"]
        assert not errors and not unexpected
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=shots / f"analyzed-{theme}-{width}.png", full_page=True)
        browser.close()
