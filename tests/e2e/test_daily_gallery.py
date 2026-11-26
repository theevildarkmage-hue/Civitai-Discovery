import base64
import hashlib
import io
import re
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
from gallery_fixture import CDN, DAY, VIDEO, gallery_fixture, sample_image
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(3440, 1440), (1440, 900), (768, 1024), (390, 844)])
def test_daily_gallery_popular_on_owned_browser(tmp_path: Path, width: int, height: int) -> None:
    archive = gallery_fixture(tmp_path)
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as content:
        content.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()
    pixels = sample_image()
    video_bytes = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_text())

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            return httpx.Response(200, content=video_bytes, headers={"Content-Type": "video/webm"})
        assert str(request.url) == CDN
        return httpx.Response(200, content=pixels, headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(upstream)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        endpoint = app.url + "/api/app-gallery?app_id=daily-gallery"
        assert httpx.get(endpoint, trust_env=False).status_code == 401
        assert httpx.get(endpoint, headers=app.headers, trust_env=False).status_code == 404
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "requestfailed",
            lambda req: (
                errors.append(req.url)
                if not (req.failure == "net::ERR_ABORTED" and "cover=true" in req.url)
                else None
            ),
        )
        page.goto(app.url)
        manager = page.get_by_role("navigation").get_by_role("button", name="App Manager")
        manager.click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": package}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        nav = page.get_by_role("navigation", name="Workspace")
        expect(nav.get_by_role("button").nth(0)).to_have_text("+ Add App")
        expect(nav.get_by_role("button").nth(1)).to_have_text("Workspace")
        expect(nav.get_by_role("button").nth(2)).to_have_text("Daily Gallery")

        if width == 768:
            page.route("**/api/app-gallery?*", lambda route: route.fulfill(status=503), times=1)
        page.get_by_role("button", name="Open Daily Gallery").click()
        if width == 768:
            expect(page.get_by_text("The gallery could not be loaded.")).to_be_visible()
            page.get_by_role("button", name="Try again").click()
        expect(page.get_by_text("Artists 1–12.", exact=False)).to_be_visible()
        expect(page.locator(".gallery-card").first).to_have_accessible_name(
            "Open artwork by NewestTie"
        )
        expect(page.get_by_text("120 reactions · 2 works")).to_be_visible()
        expect(page.get_by_label("Archive date")).to_have_value(DAY.isoformat())
        cover = page.locator(".gallery-card").first.locator("img")
        expect(cover).to_have_attribute("src", re.compile(r"cover=true$"))
        cover.evaluate("(img) => img.decode()")

        artifact = Path("artifacts/p7/daily-gallery")
        artifact.mkdir(parents=True, exist_ok=True)
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        if width == 3440:
            for surface in (".topbar-inner", ".workspace", ".artist-deck"):
                assert page.locator(surface).evaluate(
                    "(el) => { const b = el.getBoundingClientRect(); return b.left <= 42 && innerWidth - b.right <= 42; }"
                )
            assert page.locator(".artist-card").evaluate_all(
                "(cards) => { const boxes = cards.map(c => c.getBoundingClientRect()); return boxes.some(b => b.top === boxes[0].top && innerWidth - b.right <= 42); }"
            )
        page.screenshot(path=artifact / f"popular-{width}.png", full_page=True)
        card = page.get_by_role("button", name="Open artwork by DailyTotal")
        artist = page.locator(".artist-card", has=card)
        expect(artist).to_have_attribute("data-sdk-component", "artwork-card")
        expect(artist).to_have_attribute("data-presentation", "creator")
        inline_newer = artist.get_by_role("button", name="Browse newer artwork")
        inline_older = artist.get_by_role("button", name="Browse older artwork")
        progress = artist.get_by_role("group", name="Artwork carousel positions")
        first_position = progress.get_by_role("button", name="Show artwork 1 of 2")
        second_position = progress.get_by_role("button", name="Show artwork 2 of 2")
        expect(first_position).to_have_attribute("aria-current", "true")
        inline_newer.click()
        expect(second_position).to_have_attribute("aria-current", "true")
        inline_older.click()
        expect(first_position).to_have_attribute("aria-current", "true")
        second_position.focus()
        page.keyboard.press("Enter")
        expect(second_position).to_have_attribute("aria-current", "true")
        expect(artist.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href", "https://civitai.com/images/1"
        )
        artist.locator(".artist-preview img").evaluate("(img) => img.decode()")
        page.screenshot(path=artifact / f"carousel-{width}.png")
        first_position.click()
        expect(first_position).to_have_attribute("aria-current", "true")
        artist.get_by_role("button", name="Browse older artwork").click()
        expect(artist.get_by_text("2 of 2 · image")).to_be_visible()
        expect(artist.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href", "https://civitai.com/images/1"
        )
        artist.get_by_role("button", name="Browse newer artwork").click()
        expect(artist.get_by_text("1 of 2 · image")).to_be_visible()
        card.click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_text("Collection record 2 · image")).to_be_visible()
        photo = dialog.get_by_role("img", name="Artwork by DailyTotal")
        photo.evaluate("(img) => img.decode()")
        older = dialog.get_by_role("button", name="Older artwork")
        newer = dialog.get_by_role("button", name="Newer artwork")
        expect(older).to_be_enabled()
        expect(newer).to_be_disabled()
        page.screenshot(path=artifact / f"detail-{width}.png")
        older.click()
        expect(dialog.get_by_text("Collection record 1 · image")).to_be_visible()
        photo.evaluate("(img) => img.decode()")
        expect(older).to_be_disabled()
        newer.click()
        expect(dialog.get_by_text("Collection record 2 · image")).to_be_visible()
        photo.evaluate("(img) => img.decode()")
        page.keyboard.press("Escape")
        expect(card).to_be_focused()
        page.get_by_role("button", name="Next page").click()
        expect(page.get_by_text("Artists 13–17.", exact=False)).to_be_visible()
        expect(card).to_have_count(0)
        page.get_by_role("button", name="Previous page").click()
        expect(card).to_be_visible()
        page.get_by_label("Chicago time").select_option("evening")
        page.get_by_role("button", name="Show artists").click()
        video_card = page.get_by_role("button", name="Open artwork by EveningCreator")
        expect(video_card).to_be_visible()
        expect(page.get_by_role("button", name="Browse older artwork")).to_have_count(0)
        expect(page.get_by_role("button", name="Browse newer artwork")).to_have_count(0)
        expect(video_card.get_by_text("Video", exact=True)).to_be_visible()
        page.get_by_role("button", name="Play video on card").click()
        inline = page.locator(".artist-preview video")
        inline.evaluate(
            "(v) => new Promise((resolve, reject) => { if (v.currentTime > 0) resolve(true); else { const t = setTimeout(() => reject(new Error('Inline video did not advance')), 4000); v.addEventListener('timeupdate', () => { clearTimeout(t); resolve(true); }, { once: true }); } })"
        )
        expect(page.get_by_role("button", name="Pause video on card")).to_be_visible()
        page.get_by_role("button", name="Pause video on card").click()
        expect(page.locator(".artist-preview video")).to_have_count(0)
        video_card.get_by_text("EveningCreator", exact=True).click()
        player = dialog.locator("video")
        player.evaluate("(v) => v.play()")
        page.wait_for_function("document.querySelector('#app-detail-media video')?.currentTime > 0")
        page.screenshot(path=artifact / f"video-{width}.png")
        page.keyboard.press("Escape")
        expect(player).to_have_count(0)
        expect(card).to_have_count(0)
        page.get_by_role("button", name="Filters", exact=True).click()
        media_choice = page.get_by_label("Media type")
        media_choice.select_option("image")
        expect(page.get_by_text("No artists match this window", exact=False)).to_be_visible()
        media_choice.select_option("video")
        expect(video_card).to_be_visible()
        expect(page.locator(".artist-card")).to_have_count(1)
        page.screenshot(path=artifact / f"media-filter-{width}.png")
        for filtered_endpoint in ("/api/app-gallery-artwork", "/api/app-media"):
            hidden_image = page.request.get(
                f"{app.url}{filtered_endpoint}",
                params={
                    "app_id": "daily-gallery",
                    "artwork": 2,
                    "day": DAY.isoformat(),
                    "media_filter": "video",
                },
            )
            assert hidden_image.status == 404
        page.reload()
        expect(video_card).to_be_visible()
        expect(page.locator(".artist-card")).to_have_count(1)
        page.get_by_role("button", name="Filters · 1", exact=True).click()
        expect(media_choice).to_have_value("video")
        media_choice.select_option("all")
        expect(card).to_be_visible()
        page.get_by_label("Archive date").fill("2024-11-04")
        page.get_by_label("Chicago time").select_option("evening")
        page.get_by_role("button", name="Show artists").click()
        expect(page.get_by_text("No artists match this window", exact=False)).to_be_visible()
        page.get_by_role("button", name="Back to installed apps").click()
        page.get_by_role("button", name="Disable Daily Gallery").click()
        expect(page.get_by_role("button", name="Enable Daily Gallery")).to_be_visible()
        assert httpx.get(endpoint, headers=app.headers, trust_env=False).status_code == 404
        page.reload()
        manager.click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(card).to_be_visible()
        if width == 768:
            settings = page.get_by_role("navigation").get_by_role("button", name="Settings")
            settings.click()
            page.get_by_role("checkbox", name="XXX", exact=True).check()
            page.get_by_role("button", name="Save settings").click()
            expect(page.get_by_text("Settings saved.")).to_be_visible()
            manager.click()
            page.get_by_role("button", name="Open Daily Gallery").click()
            expect(page.locator(".gallery-card").first).to_have_accessible_name(
                "Open artwork by RestrictedCreator"
            )
        assert not errors
        browser.close()
