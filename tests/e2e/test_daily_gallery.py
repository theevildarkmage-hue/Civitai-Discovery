import base64
import hashlib
import io
import re
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import WEB, LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, DAY, VIDEO, gallery_fixture, sample_image
from playwright.sync_api import Request, Route, expect, sync_playwright


@pytest.mark.parametrize(
    ("width", "height", "dark"),
    [
        (3440, 1440, False),
        (1440, 900, False),
        (768, 1024, False),
        (390, 844, False),
        (1440, 900, True),
        (768, 1024, True),
    ],
)
def test_daily_gallery_popular_on_owned_browser(
    tmp_path: Path, width: int, height: int, dark: bool
) -> None:
    archive = gallery_fixture(tmp_path)
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as content:
        content.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()
    pixels = sample_image()
    media_stamp = [0.0]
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
            media=MediaRelay(httpx.MockTransport(upstream), clock=lambda: media_stamp[0]),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        endpoint = app.url + "/api/app-gallery?app_id=daily-gallery"
        assert httpx.get(endpoint, trust_env=False).status_code == 401
        assert httpx.get(endpoint, headers=app.headers, trust_env=False).status_code == 404
        # Pin desktop raster scheduling and color management as well as software
        # drawing. Leaving the color profile implicit changes the rounded edges
        # of the translucent carousel controls without changing layout or CSS.
        renderer = ["--disable-gpu", "--disable-gpu-compositing"]
        if width == 1440:
            renderer += ["--run-all-compositor-stages-before-draw", "--force-color-profile=srgb"]
            if not dark:
                renderer.append("--disable-checker-imaging")
        browser = playwright.chromium.launch(args=renderer)
        page = browser.new_page(
            viewport={"width": width, "height": height},
            has_touch=width == 768,
            locale="en-US",
            extra_http_headers=app.headers,
            service_workers="block",
            color_scheme="dark" if dark else "light",
            # This scenario exercises explicit play and stable still screenshots.
            # The companion video visibility tests exercise normal-motion autoplay.
            reduced_motion="reduce",
        )
        errors: list[str] = []
        action = "initial open"
        dispatched: dict[Request, str] = {}
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on("request", lambda req: dispatched.__setitem__(req, action))

        def on_failed(req: Request) -> None:
            if req.failure == "net::ERR_ABORTED" and (
                "cover=true" in req.url or "poster=true" in req.url
            ):
                return
            sent = dispatched.get(req, "unknown interaction")
            errors.append(
                f"{req.method} {urlsplit(req.url).path} {req.failure}, sent during {sent}, failed during {action}"
            )

        page.on("requestfailed", on_failed)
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
        expect(nav.get_by_role("button").nth(0)).to_have_accessible_name("App Manager")
        expect(nav.get_by_role("button").nth(1)).to_have_text("Daily Gallery")
        expect(nav.get_by_role("button", name="Workspace", exact=True)).to_have_count(0)

        page.get_by_role("button", name="Open Daily Gallery").click()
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
        if width in (1440, 768):
            # Guard the actual production bundle, not a dev server, mock document, or replacement stylesheet.
            shell = page.request.get(app.url + "/")
            assert shell.body() == (WEB / "index.html").read_bytes()
            for selector, attr in [
                ("script[type=module][src]", "src"),
                ('link[rel="stylesheet"]', "href"),
            ]:
                resource = page.locator(selector).get_attribute(attr)
                assert resource and resource.startswith("/assets/")
                asset = page.request.get(app.url + resource)
                assert asset.body() == (WEB / resource.removeprefix("/")).read_bytes()
            expect(page.locator("html")).to_have_css(
                "background-color", "rgb(14, 13, 23)" if dark else "rgb(239, 245, 247)"
            )
            expect(page.locator('.artist-preview img[data-loaded="true"]')).to_have_count(3)
            baseline = Path("artifacts/foundation/visual")
            baseline.mkdir(parents=True, exist_ok=True)
            theme = "dark" if dark else "light"
            # Paint the normal landing at the same position. Keep the
            # separate tablet retry flow below the visual reference.
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
            page.mouse.move(0, 0)
            page.evaluate(
                """async () => {
                    await document.fonts.ready;
                    await Promise.all(
                        [...document.querySelectorAll('.artist-preview img[data-loaded="true"]')]
                            .map(image => image.decode())
                    );
                    await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
                }"""
            )
            assert page.evaluate("scrollY") == 0
            page.screenshot(path=baseline / f"gallery-{theme}-{width}.png", animations="disabled")
            menu = page.get_by_role("button", name="Account menu")
            menu.click()
            expect(page.get_by_role("button", name="Storage", exact=True)).to_be_visible()
            page.screenshot(path=baseline / f"account-{theme}-{width}.png", animations="disabled")
            page.keyboard.press("Escape")
            expect(menu).to_be_focused()
            expect(menu).to_have_attribute("aria-expanded", "false")
        # Full-page capture can briefly change the effective viewport.
        # Capture it only after the fixed-window references.
        page.screenshot(path=artifact / f"popular-{width}.png", full_page=True)
        if width == 768:
            action = "explicit gallery retry"
            page.route("**/api/app-gallery?*", lambda route: route.fulfill(status=503), times=1)
            nav.get_by_role("button", name="Daily Gallery", exact=True).click()
            expect(page.get_by_text("The gallery could not be loaded.")).to_be_visible()
            page.get_by_role("button", name="Try again").click()
            expect(page.get_by_text("Artists 1–12.", exact=False)).to_be_visible()
        action = "artwork detail and carousel"
        card = page.get_by_role("button", name="Open artwork by DailyTotal")
        artist = page.locator(".artist-card", has=card)
        expect(artist).to_have_attribute("data-sdk-component", "artwork-card")
        expect(artist).to_have_attribute("data-presentation", "creator")
        date = artist.locator("time")
        expect(date).to_have_attribute("datetime", DAY.isoformat())
        expect(date).to_have_text("Nov 3, 2024")
        inline_newer = artist.get_by_role("button", name="Browse newer artwork")
        inline_older = artist.get_by_role("button", name="Browse older artwork")
        progress = artist.get_by_role("group", name="Artwork carousel positions")
        first_position = progress.get_by_role("button", name="Show artwork 1 of 2")
        second_position = progress.get_by_role("button", name="Show artwork 2 of 2")
        expect(first_position).to_have_attribute("aria-current", "true")
        inline_newer.click()
        expect(second_position).to_have_attribute("aria-current", "true")
        expect(date).to_have_attribute("datetime", DAY.isoformat())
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
        expect(newer).to_be_enabled()
        expect(dialog.get_by_role("status")).to_have_text("1 of 2")
        page.screenshot(path=artifact / f"detail-{width}.png")
        older.click()
        expect(dialog.get_by_text("Collection record 1 · image")).to_be_visible()
        photo.evaluate("(img) => img.decode()")
        expect(dialog.get_by_role("status")).to_have_text("2 of 2")
        page.keyboard.press("ArrowRight")
        expect(dialog.get_by_text("Collection record 2 · image")).to_be_visible()
        photo.evaluate("(img) => img.decode()")
        page.keyboard.press("ArrowLeft")
        expect(dialog.get_by_text("Collection record 1 · image")).to_be_visible()
        photo.evaluate("(img) => img.decode()")
        page.keyboard.press("Escape")
        expect(card).to_be_focused()
        expect(artist.get_by_text("2 of 2 · image")).to_be_visible()
        if width == 1440 and dark:
            pending: list[Route] = []
            callback = "**/api/app-gallery-artwork?*"
            page.route(callback, lambda route: pending.append(route))
            card.click()
            photo.evaluate("(img) => img.decode()")
            newer.click()
            expect(dialog.get_by_role("status")).to_have_text("Checking artwork…")
            page.keyboard.press("Escape")
            expect(card).to_be_focused()
            assert len(pending) == 1
            pending[0].fulfill(response=pending[0].fetch())
            page.unroute(callback)
            expect(artist.get_by_text("2 of 2 · image")).to_be_visible()
            card.click()
            expect(dialog.get_by_text("Collection record 1 · image")).to_be_visible()
            photo.evaluate("(img) => img.decode()")
            page.keyboard.press("Escape")
        action = "pinned pagination"
        page.get_by_role("button", name="Next page").click()
        expect(page.get_by_text("Artists 13–17.", exact=False)).to_be_visible()
        expect(card).to_have_count(0)
        page.get_by_role("button", name="Previous page").click()
        expect(card).to_be_visible()
        action = "evening video scope"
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
        action = "media preference reload"
        page.reload()
        expect(video_card).to_be_visible()
        expect(page.locator(".artist-card")).to_have_count(1)
        page.get_by_role("button", name="Filters · 1", exact=True).click()
        expect(media_choice).to_have_value("video")
        pending_save: list[Route] = []

        def hold_media_save(route: Route) -> None:
            if route.request.method == "PUT":
                pending_save.append(route)
            else:
                route.continue_()

        display_route = "**/api/gallery-display?*"
        page.route(display_route, hold_media_save)
        gallery_reads_before = {
            req for req in dispatched if urlsplit(req.url).path == "/api/app-gallery"
        }
        media_choice.select_option("all")
        expect(media_choice).to_be_disabled()
        expect(page.get_by_label("Chicago time")).to_have_value("evening")
        expect(video_card).to_be_visible()
        expect(card).to_have_count(0)
        action = "return to the all-day reading window"
        page.get_by_label("Chicago time").select_option("all")
        page.get_by_role("button", name="Show artists").click()
        expect(video_card).to_be_visible()
        assert len(pending_save) == 1
        pending_save[0].continue_()
        expect(card).to_be_visible()
        page.unroute(display_route, hold_media_save)
        resumed_reads = [
            req
            for req in dispatched
            if req not in gallery_reads_before and urlsplit(req.url).path == "/api/app-gallery"
        ]
        assert len(resumed_reads) == 1
        assert "segment=all" in urlsplit(resumed_reads[0].url).query
        assert "media_filter=" not in urlsplit(resumed_reads[0].url).query
        action = "open a different archive day"
        page.get_by_label("Archive date").fill("2024-11-04")
        page.get_by_label("Chicago time").select_option("evening")
        page.get_by_role("button", name="Show artists").click()
        expect(page.get_by_text("No artists match this window", exact=False)).to_be_visible()
        action = "disable and reload the module"
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Disable Daily Gallery").click()
        expect(page.get_by_role("button", name="Enable Daily Gallery")).to_be_visible()
        assert httpx.get(endpoint, headers=app.headers, trust_env=False).status_code == 404
        page.reload()
        action = "re-enable and reopen the module"
        expect(page.get_by_role("heading", name="App Manager")).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(card).to_be_visible()
        if width == 768:
            action = "reopen under the changed content policy"
            page.get_by_role("button", name="Account menu").click()
            page.get_by_role("button", name="Settings", exact=True).click()
            page.get_by_role("checkbox", name="XXX", exact=True).check()
            page.get_by_role("button", name="Save settings").click()
            expect(page.get_by_text("Settings saved.")).to_be_visible()
            manager.click()
            page.get_by_role("button", name="Open Daily Gallery").click()
            expect(page.locator(".gallery-card").first).to_have_accessible_name(
                "Open artwork by RestrictedCreator"
            )
        if (width == 1440 and dark) or width == 768:
            action = "reload the expanded creator carousel"
            media_stamp[0] += 20
            if width == 768:
                # Full-page capture can reset Chromium's device state.
                touch = page.context.new_cdp_session(page)
                touch.send(
                    "Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1}
                )
            start = Window.on(DAY, "morning").start_ms
            with archive.write() as db:
                db.executemany(
                    UPSERT,
                    [
                        Artwork(
                            id,
                            start + id,
                            "DailyTotal",
                            media_type="image",
                            rating=1,
                            thumbnail=CDN,
                            availability="available",
                        ).columns("synthetic", 1)
                        for id in range(100, 131)
                    ],
                )
            page.get_by_role("button", name="Show artists").click()
            large_card = page.locator(".artist-card", has=card)
            picker = large_card.get_by_label("Artwork position")
            # Position 2 is not among the sampled progress buttons for 33 works.
            expect(large_card.get_by_role("button", name="Show artwork 2 of 33")).to_have_count(0)
            if width == 768:
                assert page.evaluate("navigator.maxTouchPoints > 0")
                final_marker = large_card.get_by_role("button", name="Show artwork 33 of 33")
                box = final_marker.bounding_box()
                assert box is not None and box["width"] >= 24 and box["height"] >= 24
                touch_progress = large_card.get_by_role("group", name="Artwork carousel positions")
                expect(touch_progress.get_by_role("button")).to_have_count(6)
                final_marker.evaluate(
                    """marker => marker.addEventListener("pointerdown", event => {
                        marker.dataset.pointerUsed = event.pointerType;
                    }, {once: true})"""
                )
                final_marker.tap()
                expect(final_marker).to_have_attribute("data-pointer-used", "touch")
                expect(final_marker).to_have_attribute("aria-current", "true")
                expect(
                    large_card.get_by_role("link", name="Open on Civitai", exact=False)
                ).to_have_attribute("href", "https://civitai.com/images/1")
                picker.tap()
                picker.fill("2")
                large_card.get_by_role("button", name="Go", exact=True).tap()
            else:
                picker.fill("2")
                picker.press("Enter")
            expect(large_card.get_by_text("2 of 33 · image")).to_be_visible()
            expect(
                large_card.get_by_role("link", name="Open on Civitai", exact=False)
            ).to_have_attribute("href", "https://civitai.com/images/129")
            if width == 768:
                expect(large_card.locator(".artist-preview img[data-loaded=true]")).to_be_visible()
                page.screenshot(path=artifact / f"touch-exact-{theme}-{width}.png")
        assert not errors
        browser.close()
