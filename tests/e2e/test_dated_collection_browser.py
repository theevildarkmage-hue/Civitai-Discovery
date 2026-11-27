import hashlib
import io
import zipfile
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from dated_collection_fixture import item, result, seed_archive_peers
from discovery_core.app_packages import PackageManager
from discovery_core.archive import Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import ENDPOINT
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.state import CaptureUpdate, SettingsStore
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_dated_provider_fallback_retry_and_unreachable_period(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    date_a, date_b, date_c = date(2024, 11, 3), date(2024, 11, 2), date(2024, 10, 30)
    first = Window.on(date_a, "morning")
    second = Window.on(date_b, "morning")
    unavailable = Window.on(date_c, "morning")
    thin = Window.on(date(2024, 11, 10), "morning")
    # Core and the real calendar must agree on which Chicago day has finished.
    start = datetime.now(UTC).replace(microsecond=0)
    now = [start]
    received: list[tuple[int, str]] = []
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate.model_validate(
            {
                "revision": 0,
                "values": {"enabled": False, "hours": 12, "coverage": "safe", "minute": None},
            }
        )
    )
    data = DataServices(tmp_path, settings, lambda: (OWNER, "fixture-grant"), clock=lambda: now[0])

    baseline = seed_archive_peers(
        data.archive, [Window.on(date(2024, 11, day), "morning") for day in (7, 8, 9)]
    )

    def listing(request: httpx.Request) -> httpx.Response:
        assert str(request.url.copy_with(query=None)) == ENDPOINT
        assert "cookie" not in request.headers and "withMeta=false" in str(request.url)
        assert request.headers["authorization"] == "Bearer fixture-grant"
        cursor = request.url.params["cursor"]
        level = int(request.url.params["browsingLevel"])
        received.append((level, cursor))
        if str(unavailable.end_ms) in cursor:
            return result([], None)
        for index, window in enumerate((first, second, thin)):
            if str(window.end_ms) not in cursor:
                continue
            if window == first and level == 1 and cursor.startswith("feed:"):
                return httpx.Response(400)
            if window == second and now[0] == start:
                return httpx.Response(429, headers={"Retry-After": "60"})
            return result(
                [
                    item(100 + index * 10 + level, window.start_ms + 1200 + level, level),
                    item(200 + index * 10 + level, window.start_ms - 1, level),
                ],
                None,
            )
        raise AssertionError("Unexpected listing cursor")

    data.gateway.engine = httpx.MockTransport(listing)
    data.gateway.clock = lambda: now[0].timestamp()

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(data.archive),
        )

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            data=data,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            locale="en-US",
            timezone_id="Asia/Tokyo",
            color_scheme=theme,
            has_touch=width == 768,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "console",
            lambda message: errors.append(message.text) if message.type == "error" else None,
        )
        page.on(
            "requestfailed",
            lambda request: (
                errors.append(request.failure or "request failed")
                if request.failure != "net::ERR_ABORTED"
                else None
            ),
        )
        page.on(
            "response",
            lambda response: (
                errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                else None
            ),
        )
        shots = Path("artifacts/foundation/dated-collection")
        shots.mkdir(parents=True, exist_ok=True)

        def capture(state: str) -> None:
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.screenshot(path=shots / f"{state}-{theme}-{width}.png", animations="disabled")

        page.goto(app.url)
        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        setup = page.get_by_role("region", name="Build gallery archive")

        def select_day(day: date) -> None:
            page.get_by_label("Archive date").fill(day.isoformat())
            page.get_by_label("Chicago time").select_option("morning")
            page.get_by_role("button", name="Show artists", exact=True).click()

        def launch() -> None:
            expect(setup.get_by_text("Planning estimate", exact=False)).to_be_visible()
            setup.get_by_role("button", name="Build gallery", exact=True).click()

        select_day(date_a)
        expect(setup.get_by_text("Planning estimate", exact=False)).to_be_visible()
        assert not received
        launch()
        creator = page.get_by_role("button", name="Open artwork by FixtureCreator")
        expect(creator).to_be_visible(timeout=15_000)
        expect(page.get_by_text("Archive coverage complete", exact=False)).to_be_visible(
            timeout=15_000
        )
        expect(page.locator('.artist-preview img[data-loaded="true"]')).to_have_count(1)
        assert received == [
            (1, f"feed:{first.end_ms}:0"),
            (1, f"0|{first.end_ms}"),
            (2, f"feed:{first.end_ms}:0"),
        ]
        capture("historical-gallery")
        assert data.archive.overview()["records"] == baseline + 2

        select_day(date_b)
        launch()
        expect(setup.get_by_text("Waiting for Civitai to respond", exact=False)).to_be_visible(
            timeout=15_000
        )
        assert received[3:] == [(1, f"feed:{second.end_ms}:0")]
        capture("provider-wait")
        now[0] += timedelta(seconds=61)
        data.wake.set()
        expect(page.get_by_text("Archive coverage complete", exact=False)).to_be_visible(
            timeout=15_000
        )
        assert received[4:] == [(1, f"feed:{second.end_ms}:0"), (2, f"feed:{second.end_ms}:0")]
        assert data.archive.overview()["records"] == baseline + 4

        select_day(date_c)
        launch()
        expect(
            setup.get_by_text("Civitai did not return a dated listing", exact=False)
        ).to_be_visible(timeout=15_000)
        expect(
            page.get_by_text("This archive period is not verified yet.", exact=False)
        ).to_be_visible()
        assert received[6:] == [(1, f"feed:{unavailable.end_ms}:0"), (1, f"0|{unavailable.end_ms}")]
        capture("unavailable")
        select_day(date_a)
        expect(creator).to_be_visible()
        assert data.archive.overview()["records"] == baseline + 4
        select_day(date.fromisoformat(thin.day))
        launch()
        expect(
            setup.get_by_text("Civitai returned unusually few records", exact=False)
        ).to_be_visible(timeout=15_000)
        expect(setup.get_by_text("1 of 2 feeds complete", exact=False)).to_be_visible(
            timeout=15_000
        )
        expect(
            page.get_by_text("Gallery results will update when this archive period is verified.")
        ).to_be_visible()
        assert received[8:] == [(1, f"feed:{thin.end_ms}:0"), (2, f"feed:{thin.end_ms}:0")]
        assert data.archive.overview()["records"] == baseline + 6
        notices = data.archive.overview()["notices"]
        assert isinstance(notices, list) and "capture-volume-unverified" in notices
        capture("volume-unverified")
        setup.get_by_role("button", name="Stop build").click()
        expect(setup.get_by_text("Build stopped", exact=False)).to_be_visible()
        assert not errors
        browser.close()
