"""Exercise native playback and bounded recovery in the built gallery."""

import base64
import hashlib
import io
import re
import zipfile
from contextlib import contextmanager, suppress
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, gallery_fixture, sample_image
from playwright.sync_api import Error, Route, expect, sync_playwright

VIDEO = "https://image.civitai.com/fixture/owned-stream.mp4"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_shared_video_recovers_from_a_held_stream_without_replaying_a_departed_card(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET media_type='video', thumbnail=? WHERE id=4", (VIDEO,))
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as content:
        content.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    archive_package = package.getvalue()
    # A frozen ten-second generated pattern, no user artwork or audio.
    clip = base64.b64decode(Path("tests/fixtures/recovery-video.b64").read_text())
    held: list[Route] = []
    requests = []
    attempts_by_mode: list[tuple[str, str | None]] = []
    mode = "stall"
    video_request = re.compile(r"/api/app-media\?(?!.*poster=true).*\bartwork=4(?:&|$)")

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            requested = request.headers.get("range", "full")
            requests.append(requested)
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", requested)
            if match:
                start = int(match[1])
                if mode == "prefix":
                    assert start == 0
                limit = len(clip) // 2 if mode == "prefix" else len(clip)
                end = min(int(match[2]), limit - 1) if match[2] else limit - 1
                return httpx.Response(
                    206,
                    content=clip[start : end + 1],
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Range": f"bytes {start}-{end}/{len(clip)}",
                    },
                )
            return httpx.Response(200, content=clip, headers={"Content-Type": "video/mp4"})
        assert str(request.url) == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    def wire(route: Route) -> None:
        # Range is already in Playwright's captured request headers. Avoid a second
        # async protocol call before recording that the native request reached the route.
        raw_range = route.request.headers.get("range")
        attempts_by_mode.append((mode, raw_range))
        starts_range = raw_range is not None and raw_range.startswith("bytes=0-")
        if mode == "stall" or (mode == "prefix" and not starts_range):
            held.append(route)
        else:
            route.continue_()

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
        play = card.get_by_role("button", name="Play video on card")
        expect(play).to_be_visible()
        page.clock.install()
        page.route(video_request, wire)
        with page.expect_request(video_request):
            play.click()
        loading = card.get_by_text("Loading video…", exact=True)
        page.clock.run_for(2300)
        expect(loading).to_be_visible()
        assert len(held) == 1 and not requests
        original = card.locator("video").element_handle()
        assert original is not None
        screenshots = Path("artifacts/foundation/video-recovery")
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screenshots / f"loading-{width}.png")

        page.clock.fast_forward(13_500)
        expect(card.get_by_text("Retrying video…", exact=True)).to_be_visible()
        assert original.evaluate("(v) => !v.isConnected && !v.hasAttribute('src') && v.paused")
        page.screenshot(path=screenshots / f"recovering-{width}.png")
        if width == 768:
            # Run the actual card lane out of automatic reloads. Only the
            # visible explicit control is allowed to start another attempt.
            page.clock.run_for(3100)
            expect(card.get_by_text("Loading video…", exact=True)).to_be_hidden()
            page.clock.fast_forward(17_000)
            retry = card.get_by_role("button", name="Retry video", exact=True)
            expect(retry).to_be_visible()
            expect(card.locator(".artist-play")).to_be_hidden()
            expect(retry).to_have_css("background-color", "rgb(53, 36, 71)")
            expect(retry).to_have_css("color", "rgb(250, 244, 255)")
            assert len(held) == 2 and not requests
            page.clock.fast_forward(45_000)
            assert len(held) == 2
            page.screenshot(path=screenshots / "retry-exhausted-768.png")
            mode = "full"
            retry.click()
        else:
            mode = "full"
            page.clock.run_for(3100)
        recovered = card.locator("video")
        recovered.evaluate(
            """(v) => v.currentTime > 0 || new Promise((resolve, reject) => {
              const timer = setTimeout(() => reject(new Error("Recovery failed")), 4000);
              v.addEventListener("timeupdate", () => { clearTimeout(timer); resolve(true); }, {once:true});
            })"""
        )
        assert requests and len(held) == (2 if width == 768 else 1)

        card.get_by_role("button", name="Pause video on card").click()
        mode = "stall"
        attempts = len(held)
        with page.expect_request(video_request):
            play.click()
        page.clock.run_for(2300)
        expect(loading).to_be_visible()
        assert len(held) == attempts + 1
        nav.get_by_role("button", name="App Manager").click()
        page.clock.fast_forward(40_000)
        assert len(held) == attempts + 1
        expect(page.locator("video")).to_have_count(0)

        # Open a detail player on a real, only partially available MP4. Chromium
        # decodes the first range and asks for more bytes. Do not synthesize its
        # media events. The fixture stalls subsequent ranges until recovery.
        page.reload()
        nav.get_by_role("button", name="App Manager").click()
        mode = "prefix"
        page.get_by_role("button", name="Open Daily Gallery").click()
        detail_button = card.get_by_role("button", name="Artwork details")
        with page.expect_response(
            lambda response: "artwork=4" in response.url and response.status == 206,
            timeout=7000,
        ):
            detail_button.click()
        dialog = page.get_by_role("dialog")
        native = dialog.locator("video")
        first = native.element_handle()
        assert first is not None
        assert ("prefix", "bytes=0-") in attempts_by_mode, attempts_by_mode
        position = first.evaluate("""(player) => {
            player.volume = .31;
            player.playbackRate = .75;
            player.muted = true;
            return new Promise((resolve, reject) => {
                const timeout = setTimeout(() => reject(new Error(JSON.stringify({
                    position: player.currentTime, ready: player.readyState, paused: player.paused,
                    buffered: player.buffered.length ? player.buffered.end(0) : 0, error: player.error?.code
                }))), 12000);
                const check = () => {
                    if (player.currentTime < .6 || player.readyState >= 3) return;
                    clearTimeout(timeout);
                    resolve(player.currentTime);
                };
                player.addEventListener("waiting", check);
                check();
            });
        }""")
        assert position > 0.6 and len(held) > attempts + 1
        retrying = dialog.get_by_text("Retrying video…", exact=True)
        for _ in range(3):
            page.clock.fast_forward(16_000)
            if retrying.is_visible():
                break
        expect(retrying).to_be_visible()
        assert first.evaluate("(v) => !v.isConnected && !v.hasAttribute('src')")
        mode = "full"
        page.clock.run_for(11_000)
        result = native.evaluate(
            """(player, from) => new Promise((resolve, reject) => {
                const timeout = setTimeout(() => reject(new Error(JSON.stringify({
                    expected: from, position: player.currentTime, ready: player.readyState,
                    ranges: player.seekable.length, seeking: player.seeking, paused: player.paused,
                }))), 5000);
                function check() {
                    if (player.seeking || player.currentTime < from - .45) return;
                    clearTimeout(timeout);
                    resolve({rate: player.playbackRate, volume: player.volume, muted: player.muted});
                }
                player.addEventListener("timeupdate", check);
                check();
            })""",
            position,
        )
        assert result == {"rate": 0.75, "volume": 0.31, "muted": True}
        page.screenshot(path=screenshots / f"detail-resumed-{width}.png")
        kept = native.element_handle()
        assert kept is not None
        for pending in held:
            with suppress(Error):
                pending.abort("failed")
        assert kept.evaluate("(v) => v.isConnected && !v.error")
        native.evaluate("(v) => v.pause()")
        await_requests = len(requests)
        page.clock.fast_forward(25_000)
        assert len(requests) == await_requests
        assert kept.evaluate("(v) => v.isConnected && v.paused")
        page.keyboard.press("Escape")
        expect(detail_button).to_be_focused()
        # The role locator stops matching as soon as the modal is hidden, before
        # the native close event dispatches. Assert release from the actual DOM.
        expect(page.locator("#app-detail-media video")).to_have_count(0)
        assert kept.evaluate(
            "(v) => !v.isConnected && !v.hasAttribute('src') && !v.hasAttribute('poster')"
        )
        assert not errors
        browser.close()
