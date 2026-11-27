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
from gallery_fixture import DAY, gallery_fixture, sample_image
from playwright.sync_api import Route, expect, sync_playwright

CDN = "https://image.civitai.com/fixture/"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_gallery_skips_only_confirmed_missing_works_and_keeps_its_place(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    sources = {
        1: "good-one",
        2: "lost-two",
        3: "slow",
        4: "lost-four",
        5: "lost-video",
        17: "good-seventeen",
        18: "good-eighteen",
        20: "good-twenty",
        21: "lost-twenty-one",
        22: "good-twenty-two",
    }
    with archive.write() as db:
        db.executemany(
            "UPDATE metadata SET thumbnail=? WHERE id=?",
            [
                (f"{CDN}{name}.{'webm' if ident == 5 else 'png'}", ident)
                for ident, name in sources.items()
            ],
        )
        db.execute("UPDATE metadata SET creator='Three works' WHERE id IN (20,21,22)")
        db.execute("UPDATE metadata SET creator='Overlay recovery' WHERE id IN (17,18)")
        db.execute("UPDATE metadata SET reactions=800 WHERE id=18")
        db.execute("UPDATE metadata SET reactions=42 WHERE id=1")
        db.execute("UPDATE metadata SET reactions=1000 WHERE id=22")
    missing = {"lost-two", "lost-four", "lost-twenty-one", "lost-video"}
    received: list[str] = []
    now = [1.0]

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        key = request.url.path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        assert key in sources.values()
        received.append(key)
        if key in missing:
            return httpx.Response(410)
        if key == "slow":
            return httpx.Response(503)
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as zipped:
        zipped.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    content = package.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media), clock=lambda: now[0]),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme="dark" if width == 1440 else "light",
            # This case identifies the missing video through explicit playback.
            # Viewport-triggered playback has its own acceptance scenarios.
            reduced_motion="reduce",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": content}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(content).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        daily = page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        three = page.get_by_role("button", name="Open artwork by Three works", exact=True)
        daily_card, three_card = daily.locator("../.."), three.locator("../..")
        expect(daily_card.get_by_text("1 of 1 · image")).to_be_visible()
        expect(daily_card.get_by_text("42 reactions · 1 work")).to_be_visible()
        expect(
            daily_card.get_by_role("link", name="Open on Civitai", exact=False)
        ).to_have_attribute("href", "https://civitai.com/images/1")
        assert received.count("lost-four") == received.count("lost-two") == 1
        expect(
            page.get_by_role("button", name="Open artwork by NewestTie", exact=True)
        ).to_have_count(0)
        expect(daily_card.get_by_role("button", name="Browse older artwork")).to_be_hidden()
        expect(
            page.get_by_role("button", name="Open artwork by SingleHit", exact=True)
            .locator("..")
            .get_by_role("button", name="Retry preview")
        ).to_be_visible()
        expect(three.locator("img[data-loaded=true]")).to_be_visible()
        three_card.get_by_role("button", name="Browse older artwork").click()
        expect(three_card.get_by_text("2 of 2 · image")).to_be_visible()
        expect(
            three_card.get_by_role("link", name="Open on Civitai", exact=False)
        ).to_have_attribute("href", "https://civitai.com/images/20")
        assert received.count("lost-twenty-one") == 1
        three_card.get_by_role("button", name="Browse newer artwork").click()
        expect(three_card.get_by_text("1 of 2 · image")).to_be_visible()
        expect(three.locator("img[data-loaded=true]")).to_be_visible()
        # Hold the real server's answer for an open detail, then navigate to the
        # next work. Its stale response must not switch the current artwork.
        held: list[Route] = []
        full_media = re.compile(r"/api/app-media\?.*\bartwork=22(?:&|$)(?!.*\bcover=)")
        page.route(full_media, lambda route: held.append(route))
        missing.add("good-twenty-two")
        three.click()
        detail = page.get_by_role("dialog")
        expect(detail.get_by_text("Collection record 22 · image")).to_be_visible()
        detail.get_by_role("button", name="Older artwork").click()
        expect(detail.get_by_text("Collection record 20 · image")).to_be_visible()
        assert len(held) == 1
        unavailable = held.pop()
        response = unavailable.fetch()
        assert response.status == 404 and response.headers["server-timing"] == "cad-missing-media"
        unavailable.fulfill(response=response)
        expect(detail.locator("img")).to_be_visible()
        expect(detail.get_by_text("Collection record 20 · image")).to_be_visible()
        page.unroute(full_media)
        detail.get_by_role("button", name="Close").click()
        # A fresh request for 22 now skips it before it can be selected again.
        three_card.get_by_role("button", name="Browse newer artwork").click()
        expect(three_card.get_by_text("1 of 1 · image")).to_be_visible()
        three.click()
        expect(detail.get_by_text("Collection record 20 · image")).to_be_visible()
        expect(detail.get_by_role("button", name="Older artwork")).to_be_hidden()
        detail.get_by_role("button", name="Close").click()
        expect(three).to_be_focused()
        expect(three_card.get_by_text("1 of 1 · image")).to_be_visible()
        target = Path("artifacts/foundation/unavailable-artwork")
        target.mkdir(parents=True, exist_ok=True)
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.screenshot(path=target / f"gallery-{width}.png")

        overlay = page.get_by_role("button", name="Open artwork by Overlay recovery", exact=True)
        expect(overlay.locator("img[data-loaded=true]")).to_be_visible()
        missing.add("good-eighteen")
        overlay.click()
        expect(detail.get_by_text("Collection record 17 · image")).to_be_visible()
        detail.get_by_role("button", name="Close").click()
        expect(overlay).to_be_focused()

        missing.add("good-twenty")
        three.click()
        expect(detail).not_to_be_visible()
        expect(three).to_have_count(0)
        expect(daily).to_be_visible()
        expect(page.locator(".gallery-card:focus")).to_have_count(1)
        evening = page.get_by_role("button", name="Open artwork by EveningCreator", exact=True)
        evening.locator("..").get_by_role("button", name="Play video on card").click()
        expect(evening).to_have_count(0)
        assert received.count("lost-video") == 1
        assert received.count("lost-twenty-one") == 1
        requested: dict[str, str | float | bool] = {
            "app_id": "daily-gallery",
            "day": DAY.isoformat(),
            "artwork": "4",
            "cover": "true",
        }
        cached = page.request.get(f"{app.url}/api/app-media", params=requested)
        assert cached.status == 404 and cached.headers["server-timing"] == "cad-missing-media"
        assert received.count("lost-four") == 1
        with archive.write() as db:
            db.execute("UPDATE metadata SET thumbnail=? WHERE id=4", (f"{CDN}good-one.png",))
        changed = page.request.get(f"{app.url}/api/app-media", params=requested)
        assert changed.ok and "server-timing" not in changed.headers
        with archive.connection() as db:
            assert (
                db.execute("SELECT availability FROM metadata WHERE id=2").fetchone()[0]
                == "available"
            )
        assert not errors
        browser.close()
