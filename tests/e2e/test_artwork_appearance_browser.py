import base64
import hashlib
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, VIDEO, gallery_fixture, sample_image, wait_for_playback
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_presentation_size_changes_in_place_and_detail_sound_is_independent(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    archive_package = io.BytesIO()
    with zipfile.ZipFile(archive_package, "w") as payload:
        payload.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = archive_package.getvalue()
    clip = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_text())

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            return httpx.Response(200, content=clip, headers={"Content-Type": "video/webm"})
        assert str(request.url) == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            seen=SeenStore(tmp_path / "views.sqlite"),
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(upstream)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme="dark" if width == 1440 else "light",
            reduced_motion="reduce",
        )
        errors: list[str] = []
        decisions: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "request",
            lambda request: (
                decisions.append(request.url)
                if "/api/app-gallery?" in request.url or "/api/data" in request.url
                else None
            ),
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": package}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        artwork = page.get_by_role("button", name="Open artwork by EveningCreator", exact=True)
        card = page.locator(".artist-card", has=artwork)
        expect(card).to_be_visible()
        viewed = page.get_by_label("Previously viewed artwork")
        expect(viewed).to_have_value("dim")
        shots = Path("artifacts/foundation/artwork-appearance")
        shots.mkdir(parents=True, exist_ok=True)

        def metrics() -> dict[str, float]:
            measured = card.evaluate("""(tile) => {
                const select = name => tile.querySelector(name);
                return {
                    stage: select('.artist-stage').getBoundingClientRect().height,
                    avatar: select('.artist-initial').getBoundingClientRect().width,
                    name: parseFloat(getComputedStyle(select('.artist-identity strong')).fontSize),
                    overflow: document.body.scrollWidth - innerWidth,
                };
            }""")
            return cast("dict[str, float]", measured)

        large = metrics()
        gear = page.get_by_label("Gallery appearance", exact=True)
        gear.click()
        resize = page.get_by_role("slider", name="Card size")
        expect(resize).to_have_attribute("aria-valuetext", "Large")
        before_resize = list(decisions)
        resize.press("ArrowLeft")
        expect(resize).to_have_attribute("aria-valuetext", "Medium")
        medium = metrics()
        resize.press("Home")
        expect(resize).to_have_attribute("aria-valuetext", "Small")
        small = metrics()
        assert all(small[k] < medium[k] < large[k] for k in ("stage", "avatar", "name"))
        assert small["stage"] < large["stage"] * 0.7
        assert all(values["overflow"] <= 1 for values in (large, medium, small))
        assert decisions == before_resize
        page.screenshot(path=shots / f"small-cards-{width}.png")
        resize.press("Escape")
        expect(gear).to_be_focused()
        viewed.select_option("show")
        page.reload()
        expect(card).to_be_visible()
        assert metrics() == small
        expect(viewed).to_have_value("show")
        gear.click()
        expect(resize).to_have_attribute("aria-valuetext", "Small")
        page.get_by_role("button", name="Reset card size").click()
        expect(resize).to_have_attribute("aria-valuetext", "Large")
        assert metrics() == large
        expect(viewed).to_have_value("show")
        resize.press("Escape")

        card.get_by_role("button", name="Play video on card").click()
        inline = card.locator("video")
        expect(inline).to_have_js_property("muted", True)
        card.get_by_role("button", name="Artwork details").click()
        detail = page.get_by_role("dialog")
        expect(inline).to_have_count(0)
        expect(detail.locator("video")).to_have_js_property("muted", False)
        page.keyboard.press("Escape")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        audio = page.get_by_role("checkbox", name="Play sound in artwork details")
        expect(audio).to_be_checked()
        coverage = page.get_by_label("Collection ratings")
        expect(coverage).to_have_value("all")
        coverage.select_option("mature")
        audio.uncheck()
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        saved = page.request.get(f"{app.url}/api/settings").json()["values"]
        assert saved["collection_coverage"] == "mature"
        assert saved["preview_ratings"] == ["PG", "PG-13"]
        assert saved["detail_video_sound"] is False
        page.screenshot(path=shots / f"sound-setting-{width}.png", full_page=True)

        fresh = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            color_scheme="dark" if width == 1440 else "light",
        )
        fresh.goto(app.url)
        fresh.get_by_role("navigation").get_by_role("button", name="Daily Gallery").click()
        reopened = fresh.locator(
            ".artist-card",
            has=fresh.get_by_role("button", name="Open artwork by EveningCreator", exact=True),
        )
        reopened.get_by_role("button", name="Artwork details").click()
        restored = fresh.get_by_role("dialog").locator("video")
        expect(restored).to_have_js_property("muted", True)
        wait_for_playback(restored)
        fresh.screenshot(path=shots / f"restored-silent-detail-{width}.png")
        assert not errors
        browser.close()
