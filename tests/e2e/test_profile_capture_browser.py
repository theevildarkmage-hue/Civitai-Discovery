import json
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.archive import CHICAGO, Artwork, Window
from discovery_core.civitai_gateway import GatewayError, Page
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from discovery_core.state import SettingsStore
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_profile_capture_saves_schedule_and_manually_collects_with_auto_off(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    clock = [datetime(2026, 11, 25, 8, tzinfo=CHICAGO)]
    allowed = [False]
    started = Event()
    release = Event()
    captured: list[int] = []

    def fetch(level: int, cursor: str | None, stop: Event) -> Page:
        assert level in {1, 2} and not stop.is_set()
        captured.append(level)
        if not started.is_set():
            started.set()
            assert release.wait(8)
            raise GatewayError("fixture-throttle", 60)
        active = data.archive.due(
            int(clock[0].timestamp()), ratings=(level,), windows=data.manual_windows
        )
        assert active is not None
        opening = active.window.start_ms
        return Page(
            (
                Artwork(opening // 1000 + level, opening + 500, rating=level),
                Artwork(31, opening - 1, rating=level),
            ),
            None,
        )

    settings = SettingsStore(tmp_path / "settings.json")
    data = DataServices(
        tmp_path,
        settings,
        lambda: credentials() if allowed[0] else None,
        fetch,
        clock=lambda: clock[0],
    )
    data.archive.mark_trigger(int(clock[0].timestamp()))
    unrelated = Window.on(clock[0].date() - timedelta(days=7), "morning")
    data.archive.queue((unrelated,), ratings=(1,))
    wire = SocialGateway(credentials, httpx.MockTransport(lambda _: httpx.Response(500)))
    manifest = tmp_path / "modules" / "my-profile" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/my-profile/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            settings,
            services.recovery,
            lambda _: [],
            social=SocialSnapshots(tmp_path / "social.json", wire),
            profile_features=ProfileFeatures(wire),
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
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
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        panel = page.get_by_role("region", name="Archive collection")
        auto = panel.get_by_role("checkbox", name="Collect automatically")
        hours = panel.get_by_label("Collection interval")
        ratings = panel.get_by_label("Collection ratings")
        minute = panel.get_by_label("Time of day to collect (Chicago)")
        expect(auto).to_be_checked()
        expect(hours).to_have_value("12")
        expect(ratings).to_have_value("all")
        hours.select_option("24")
        ratings.select_option("safe")
        minute.fill("15:30")
        save = panel.get_by_role("button", name="Save capture settings")
        save.click()
        expect(panel.get_by_text("Capture settings saved.", exact=True)).to_be_visible()
        expect(panel.get_by_role("status")).to_contain_text("3:30")
        shots = Path("artifacts/foundation/profile-capture")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"scheduled-{theme}-{width}.png", full_page=True)
        expect(minute).to_have_value("15:30")

        account = page.get_by_role("button", name="Account menu")
        account.click()
        page.get_by_role("button", name="Settings", exact=True).click()
        preferences = page.get_by_role("group", name="Metadata collection")
        expect(preferences.get_by_label("Collection interval")).to_have_value("24")
        expect(preferences.get_by_label("Collection ratings")).to_have_value("safe")
        expect(preferences.get_by_label("Time of day to collect (Chicago)")).to_have_value("15:30")
        preferences.get_by_role("checkbox", name="Collect automatically").uncheck()
        page.get_by_role("button", name="Save settings", exact=True).click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        profile = nav.get_by_role("button", name="My Profile", exact=True)
        profile.click()
        expect(auto).not_to_be_checked()
        expect(panel.get_by_role("status")).to_contain_text("Automatic collection is off.")

        before = data.archive.last_trigger()
        allowed[0] = True
        assert data.capture_step(int(clock[0].timestamp())) == 0 and not captured
        panel.get_by_role("button", name="Collect now").click()
        try:
            assert started.wait(4)
            expect(panel.get_by_role("status")).to_contain_text(
                "Collecting archive metadata.", timeout=8000
            )
            page.screenshot(path=shots / f"collecting-{theme}-{width}.png", full_page=True)
        finally:
            release.set()
        expect(panel.get_by_role("status")).to_contain_text("Provider retry is due", timeout=9000)
        assert data.archive.last_trigger() == before and set(captured) <= {1, 2}
        clock[0] += timedelta(seconds=65)
        data.wake.set()
        expect(panel.get_by_role("status")).to_contain_text(
            "1 feed checkpoint is queued or incomplete.", timeout=12_000
        )
        records = data.archive.overview()["records"]
        assert isinstance(records, int) and records > 0
        genuine = data.archive.due(int(clock[0].timestamp()), ratings=(1,))
        assert genuine is not None and genuine.window == unrelated and genuine.pages == 0
        panel.get_by_role("button", name="Open Storage").click()
        expect(page.locator("#data")).to_be_visible()
        profile.click()
        panel.get_by_role("button", name="Open Diagnostics").click()
        expect(page.locator("#diagnostics")).to_be_visible()
        with page.expect_download() as export:
            page.get_by_role("button", name="Download report").click()
        report = json.loads(export.value.path().read_text(encoding="utf-8"))
        codes = [event["code"] for event in report["events"]]
        assert {"settings_saved", "capture_requested", "capture_retry_wait"}.issubset(codes)
        profile.click()
        panel.get_by_role("button", name="Use a spread-out time").click()
        expect(minute).to_have_value("")
        save.click()
        expect(panel.get_by_text("Capture settings saved.", exact=True)).to_be_visible()
        page.reload()
        expect(auto).not_to_be_checked()
        expect(minute).to_have_value("")
        assert data.capture_seed == DataServices(tmp_path, settings, lambda: None).capture_seed
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=shots / f"disabled-{theme}-{width}.png", full_page=True)

        # The application must not present a next run or promise work after the worker exits.
        data.shutdown.set()
        data.wake.set()
        assert data.worker is not None
        data.worker.join(timeout=3)
        assert not data.worker.is_alive()
        page.reload()
        expect(panel.get_by_role("status")).to_contain_text("The collection worker stopped.")
        expect(panel.get_by_role("button", name="Collect now")).to_be_disabled()
        page.screenshot(path=shots / f"stopped-{theme}-{width}.png", full_page=True)
        assert not errors
        browser.close()
