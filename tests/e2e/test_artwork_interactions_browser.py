import base64
import hashlib
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, VIDEO, gallery_fixture, sample_image, wait_for_playback
from playwright.sync_api import Locator, Route, expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(768, 1024), (390, 844)])
def test_responsive_controls_keep_native_keys_and_coverage_refresh_keeps_scroll(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET media_type='video',thumbnail=? WHERE id=2", (VIDEO,))
    clip = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def media(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            return httpx.Response(200, content=clip, headers={"Content-Type": "video/webm"})
        assert str(request.url) == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive_package:
        archive_package.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
            has_touch=True,
            color_scheme="light" if width == 768 else "dark",
            extra_http_headers=app.headers,
        )
        page = context.new_page()
        errors: list[str] = []
        moves: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "request",
            lambda request: (
                moves.append(request.url) if "/api/app-gallery-artwork?" in request.url else None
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
        artwork = page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        card = page.locator(".artist-card", has=artwork)
        link = card.get_by_role("link", name="Open on Civitai", exact=False)
        expect(link).to_have_attribute("href", "https://civitai.com/images/2")
        older = card.get_by_role("button", name="Browse older artwork")
        newer = card.get_by_role("button", name="Browse newer artwork")
        for arrow in (older, newer):
            assert arrow.evaluate("""button => {
                const area = button.getBoundingClientRect();
                const icon = button.querySelector('svg').getBoundingClientRect();
                return area.width >= 36 && area.height >= 36 &&
                    Math.abs((area.left + area.width/2) - (icon.left + icon.width/2)) < .6 &&
                    Math.abs((area.top + area.height/2) - (icon.top + icon.height/2)) < .6;
            }""")

        def tap(control: Locator) -> None:
            control.scroll_into_view_if_needed()
            box = control.bounding_box()
            assert box is not None
            page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

        tap(older)
        expect(link).to_have_attribute("href", "https://civitai.com/images/1")
        tap(newer)
        expect(link).to_have_attribute("href", "https://civitai.com/images/2")
        info = card.get_by_role("button", name="Artwork details")
        tap(info)
        modal = page.get_by_role("dialog")
        player = modal.locator("video")
        wait_for_playback(player)
        player.focus()
        expect(player).to_be_focused()
        before_keys = list(moves)
        player.press("ArrowLeft")
        expect(modal.get_by_text("Collection record 2 · video", exact=True)).to_be_visible()
        navigate = modal.get_by_role("button", name="Older artwork")
        navigate.press("Shift+ArrowRight")
        assert moves == before_keys
        shots = Path("artifacts/foundation/artwork-interactions")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"native-detail-{width}.png")
        page.set_viewport_size({"width": height, "height": width})
        expect(modal.get_by_role("button", name="Close detail")).to_be_in_viewport(ratio=1)
        expect(navigate).to_be_in_viewport(ratio=1)
        assert page.locator("body").evaluate("el => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=shots / f"landscape-detail-{width}.png")
        navigate.press("ArrowRight")
        expect(modal.get_by_text("Collection record 1 · image", exact=True)).to_be_visible()
        expect(navigate).to_be_focused()
        expect(player).to_have_count(0)
        page.keyboard.press("Escape")
        expect(modal).to_have_count(0)
        expect(link).to_have_attribute("href", "https://civitai.com/images/1")
        page.set_viewport_size({"width": width, "height": height})

        controls = context.new_page()
        controls.goto(app.url)
        controls.get_by_role("button", name="Account menu").click()
        controls.get_by_role("button", name="Settings", exact=True).click()
        rating = controls.get_by_role("checkbox", name="PG-13", exact=True)
        expect(rating).to_be_checked()
        rating.uncheck()
        page.evaluate("() => window.scrollTo({top: 360, behavior: 'instant'})")
        original = page.evaluate("scrollY")
        assert original >= 300
        held: list[Route] = []
        page.route("**/api/app-gallery?*", lambda route: held.append(route))
        with controls.expect_response(lambda response: response.request.method == "PUT") as outcome:
            with page.expect_request("**/api/app-gallery?*", timeout=6000):
                controls.get_by_role("button", name="Save settings").click()
        assert outcome.value.ok and outcome.value.json()["values"]["preview_ratings"] == ["PG"]
        expect(
            page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        ).to_have_count(0)
        assert page.evaluate("scrollY") == original and len(held) == 1
        request = held.pop()
        request.fulfill(response=request.fetch())
        expect(artwork).to_have_count(1)
        assert page.evaluate("scrollY") == original
        page.bring_to_front()
        page.screenshot(path=shots / f"retained-scroll-{width}.png")
        assert not errors
        browser.close()
