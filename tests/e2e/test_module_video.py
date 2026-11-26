import base64
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from playwright.sync_api import expect, sync_playwright

URL = "https://image.civitai.com/synthetic/sample.webm"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_module_video_lifecycle_on_owned_server(tmp_path: Path, width: int, height: int) -> None:
    video_bytes = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_text())
    package = tmp_path / "modules" / "field-notes"
    package.mkdir(parents=True)
    (package / "app.json").write_bytes(Path("modules/field-notes/app.json").read_bytes())
    sent = []

    def upstream(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == URL
        assert "authorization" not in request.headers
        sent.append(request.headers.get("range"))
        return httpx.Response(200, content=video_bytes, headers={"Content-Type": "video/webm"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [
                {"id": 17, "creator": "Synthetic Video", "media_type": "video", "thumbnail": URL}
            ],
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(upstream)),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response", lambda res: errors.append(str(res.status)) if res.status >= 400 else None
        )

        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Field Notes").click()
        page.get_by_role("button", name="Open Field Notes").click()
        expect(page.get_by_role("button", name="Synthetic Video")).to_be_visible()
        assert not sent
        page.get_by_role("button", name="Synthetic Video").click()
        video = page.locator("video")
        expect(video).to_have_attribute("src", "/api/app-media?app_id=field-notes&artwork=17")
        video.evaluate("(v) => v.play()")
        video.evaluate("""v => v.currentTime > 0 ? true : new Promise((resolve, reject) => {
          const timeout = setTimeout(() => reject(new Error("Playback did not advance")), 4000);
          v.addEventListener("timeupdate", () => { clearTimeout(timeout); resolve(true); }, {once: true});
        })""")
        assert sent
        artifacts = Path("artifacts/p5/modules")
        artifacts.mkdir(parents=True, exist_ok=True)
        dialog = page.get_by_role("dialog")
        assert dialog.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
        page.screenshot(path=artifacts / f"video-dialog-{width}.png")
        page.keyboard.press("Escape")
        expect(page.locator("video")).to_have_count(0)
        expect(page.get_by_role("button", name="Synthetic Video")).to_be_focused()
        assert not errors
        browser.close()
