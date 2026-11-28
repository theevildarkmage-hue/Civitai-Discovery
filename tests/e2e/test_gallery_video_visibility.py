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
from gallery_fixture import CDN, DAY, gallery_fixture, sample_image
from playwright.sync_api import expect, sync_playwright

VIDEO = "https://image.civitai.com/fixture/stage/original=true/sample.webm"
POSTER = "https://image.civitai.com/fixture/stage/anim=false,transcode=true,width=768/sample.webm"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_inline_video_obeys_the_visible_artwork_threshold_and_dialog(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET media_type='video', thumbnail=? WHERE id=4", (VIDEO,))
        db.execute("UPDATE metadata SET media_type='image', thumbnail=? WHERE id=5", (CDN,))
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as content:
        content.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    archive_package = package.getvalue()
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_text())
    starts: list[str] = []
    posters: list[str] = []
    poster_missing = False

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            starts.append(request.headers.get("range", "full"))
            return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
        if str(request.url) == POSTER:
            assert "range" not in request.headers
            posters.append(str(request.url))
            if poster_missing:
                return httpx.Response(404)
            return httpx.Response(
                200, content=sample_image(), headers={"Content-Type": "image/png"}
            )
        assert str(request.url) == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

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
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            color_scheme="dark" if width == 1440 else "light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        nav = page.get_by_role("navigation", name="Workspace")
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": archive_package}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(archive_package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        card = page.locator(".artist-card").filter(has_text="NewestTie")
        stage = card.locator(".artist-stage")
        expect(stage).to_be_visible()
        expect(card.locator(".artist-preview img")).to_have_attribute("data-loaded", "true")
        assert posters == [POSTER]
        poster_request = (
            f"{app.url}/api/app-media?app_id=daily-gallery&artwork=4&day={DAY}&poster=true"
        )
        assert page.request.get(poster_request, headers={"range": "bytes=0-"}).status == 416
        denied = poster_request.replace("artwork=4&", "artwork=7&")
        assert page.request.get(denied).status == 404
        assert posters == [POSTER]
        start = stage.bounding_box()
        assert start is not None
        short = int(start["y"] + start["height"] * 0.45)

        def advance() -> None:
            video_handle = card.locator("video")
            expect(video_handle).to_be_visible()
            video_handle.evaluate(
                """(v) => new Promise((resolve, reject) => {
                  if (v.currentTime > .02 && !v.paused) return resolve(true);
                  const timeout = setTimeout(() => reject(new Error("No playback progress")), 4000);
                  v.addEventListener("timeupdate", () => { clearTimeout(timeout); resolve(true); }, {once:true});
                })"""
            )
            expect(page.locator(".artist-preview video")).to_have_count(1)

        # Nothing starts when the browser requests reduced motion, including in a large viewport.
        page.wait_for_timeout(450)
        assert not starts
        screenshots = Path("artifacts/foundation/video-visibility")
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screenshots / f"poster-{width}.png")
        page.set_viewport_size({"width": width, "height": short})
        page.emulate_media(reduced_motion="no-preference")
        page.wait_for_timeout(450)
        assert not starts
        page.set_viewport_size({"width": width, "height": height})
        advance()
        page.screenshot(path=screenshots / f"playing-{width}.png")
        page.set_viewport_size({"width": width, "height": short})
        expect(page.locator(".artist-preview video")).to_have_count(0)
        page.set_viewport_size({"width": width, "height": height})
        advance()
        if width == 1440:
            stage.evaluate("""(stage) => {
                const nav = stage.ownerDocument.getElementById("navigation");
                const spacer = stage.ownerDocument.createElement("div");
                spacer.style.height = "100vh";
                spacer.dataset.testScrollSpace = "";
                stage.ownerDocument.body.append(spacer);
                const box = stage.getBoundingClientRect();
                window.scrollBy({
                    top: box.top + box.height * 0.46 - nav.offsetHeight,
                    behavior: 'instant',
                });
            }""")
            advance()
            nav.evaluate("""(nav) => {
                nav.style.paddingBottom = '4rem';
                nav.style.marginBottom = '-3.2rem';
            }""")
            cropped = stage.evaluate("""(stage) => {
                const box = stage.getBoundingClientRect();
                const edge = document.getElementById("navigation").getBoundingClientRect().bottom;
                return (box.bottom - edge) / box.height;
            }""")
            assert 0 < cropped < 0.5
            expect(page.locator(".artist-preview video")).to_have_count(0)
            nav.evaluate("""(nav) => {
                nav.style.removeProperty('padding-bottom');
                nav.style.removeProperty('margin-bottom');
            }""")
            advance()
            # A native media event can arrive between geometry changes, before
            # the scheduled visibility frame sees the brief occlusion.
            assert stage.evaluate("""stage => {
                const nav = document.getElementById("navigation");
                const video = stage.querySelector("video");
                nav.style.paddingBottom = "4rem";
                nav.style.marginBottom = "-3.2rem";
                const box = stage.getBoundingClientRect();
                const share = (box.bottom - nav.getBoundingClientRect().bottom) / box.height;
                video.dispatchEvent(new Event("progress"));
                nav.style.removeProperty("padding-bottom");
                nav.style.removeProperty("margin-bottom");
                return share > 0 && share < .5 && !video.isConnected;
            }""")
            advance()
            page.evaluate("""() => {
                window.scrollTo(0, 0);
                document.querySelector('[data-test-scroll-space]').remove();
            }""")

        card.get_by_role("button", name="Pause video on card").click()
        page.set_viewport_size({"width": width, "height": height + 15})
        page.wait_for_timeout(450)
        expect(page.locator(".artist-preview video")).to_have_count(0)
        page.emulate_media(reduced_motion="reduce")
        card.get_by_role("button", name="Play video on card").click()
        advance()
        detail_button = card.get_by_role("button", name="Artwork details")
        detail_button.click()
        expect(page.get_by_role("dialog").locator("video")).to_be_visible()
        expect(page.locator(".artist-preview video")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(detail_button).to_be_focused()
        card.get_by_role("button", name="Play video on card").click()
        advance()
        nav.get_by_role("button", name="App Manager").click()
        expect(page.locator("video")).to_have_count(0)
        # A fresh document cannot reuse the earlier decoded image from Chromium's
        # in-document image store, even when the response is marked no-store.
        page.reload()
        nav.get_by_role("button", name="App Manager").click()
        open_gallery = page.get_by_role("button", name="Open Daily Gallery")
        expect(open_gallery).to_be_visible()
        poster_missing = True
        seen_posters = len(posters)
        with page.expect_response(
            lambda response: "artwork=4" in response.url and "poster=true" in response.url,
            timeout=7000,
        ) as missing:
            open_gallery.click()
            stage.evaluate("(stage) => stage.scrollIntoView({block:'center'})")
        assert missing.value.status == 204
        assert len(posters) == seen_posters + 1
        expect(card.locator(".artist-preview img")).to_have_count(0)
        page.screenshot(path=screenshots / f"poster-missing-{width}.png")
        card.get_by_role("button", name="Play video on card").click()
        advance()
        assert not errors
        browser.close()
