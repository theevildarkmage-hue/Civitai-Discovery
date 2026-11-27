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
from gallery_fixture import CDN, DAY, gallery_fixture, sample_image
from playwright.sync_api import expect, sync_playwright


def original(slug: str) -> str:
    return f"https://image.civitai.com/fixture/{slug}/original=true/source.png"


def generated(slug: str) -> str:
    return f"https://image.civitai.com/fixture/{slug}/width=768/source.png"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_generated_photo_cover_recovers_once_and_reauthorizes_original(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.executemany(
            "UPDATE metadata SET thumbnail=? WHERE id=?",
            [
                (original("missing"), 4),
                (original("bad-type"), 2),
                (original("temporary"), 3),
                (CDN, 22),
                (original("reclassified"), 21),
                (original("corrupt"), 20),
                (original("bad-original"), 19),
                (original("far"), 15),
                (original("not-allowed"), 7),
            ],
        )
    visits: list[str] = []
    now = [1.0]

    def media(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        source = str(request.url)
        visits.append(source)
        if source == generated("missing"):
            return httpx.Response(404)
        if source == generated("bad-original"):
            return httpx.Response(404)
        if source == generated("bad-type"):
            return httpx.Response(200, content=b"not-image", headers={"Content-Type": "image/png"})
        if source == generated("temporary"):
            if visits.count(source) == 1:
                return httpx.Response(503)
            return httpx.Response(
                200, content=sample_image(), headers={"Content-Type": "image/png"}
            )
        if source == generated("reclassified"):
            with archive.write() as db:
                db.execute("UPDATE metadata SET rating=16 WHERE id=21")
            return httpx.Response(410)
        if source in (generated("corrupt"), original("bad-original")):
            # The relay accepts the PNG signature but Chromium cannot decode the image.
            return httpx.Response(
                200, content=sample_image()[:24], headers={"Content-Type": "image/png"}
            )
        assert source in {
            original("missing"),
            original("bad-type"),
            original("corrupt"),
            generated("far"),
            CDN,
        }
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
            viewport={"width": width, "height": 620},
            extra_http_headers=app.headers,
            color_scheme="dark" if width == 1440 else "light",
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
        with page.expect_response(
            lambda item: "artwork=3" in item.url and "cover=true" in item.url
        ) as outage:
            page.get_by_role("button", name="Open Daily Gallery").click()
        assert outage.value.status == 502
        assert generated("far") not in visits and original("far") not in visits
        page.set_viewport_size({"width": width, "height": height})
        for name in ("NewestTie", "DailyTotal", "Extra 22"):
            card = page.get_by_role("button", name=f"Open artwork by {name}", exact=True)
            card.scroll_into_view_if_needed()
            cover = card.locator('.artist-preview img[data-loaded="true"]')
            expect(cover).to_be_visible()
            cover.evaluate("img => img.decode()")
        reclassified = page.get_by_role("button", name="Open artwork by Extra 21", exact=True)
        reclassified.scroll_into_view_if_needed()
        page.wait_for_function("""() => performance.getEntriesByType('resource').some(
            row => row.name.includes('artwork=21') && row.name.includes('cover=true')
        )""")
        expect(reclassified.locator(".artist-preview img")).to_have_count(0)
        undecodable = page.get_by_role("button", name="Open artwork by Extra 20", exact=True)
        undecodable.scroll_into_view_if_needed()
        decoded = undecodable.locator('.artist-preview img[data-loaded="true"]')
        expect(decoded).to_have_attribute("src", re.compile("original_cover=true"))
        decoded.evaluate("img => img.decode()")
        bad_original = page.get_by_role("button", name="Open artwork by Extra 19", exact=True)
        bad_original.scroll_into_view_if_needed()
        expect(
            bad_original.locator("..").get_by_role("button", name="Retry preview")
        ).to_be_visible()
        for slug in ("missing", "bad-type", "corrupt", "bad-original"):
            assert visits.count(generated(slug)) == visits.count(original(slug)) == 1
            assert visits.index(generated(slug)) < visits.index(original(slug))
        assert visits.count(generated("temporary")) == 1
        assert visits.count(generated("reclassified")) == 1
        assert original("reclassified") not in visits and original("temporary") not in visits
        for ident in (7, 21):
            blocked = page.request.get(
                f"{app.url}/api/app-media",
                params={
                    "app_id": "daily-gallery",
                    "artwork": ident,
                    "cover": "true",
                    "original_cover": "true",
                    "day": DAY.isoformat(),
                },
            )
            assert blocked.status == 404
        invalid_flag = page.request.get(
            f"{app.url}/api/app-media",
            params={
                "app_id": "daily-gallery",
                "artwork": 4,
                "original_cover": "true",
                "day": DAY.isoformat(),
            },
        )
        assert invalid_flag.status == 404
        assert not any("not-allowed" in source for source in visits)
        assert not errors
        target = Path("artifacts/foundation/cover-recovery")
        target.mkdir(parents=True, exist_ok=True)
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        expect(page.locator("nav[data-scrolled]")).to_have_count(0)
        page.screenshot(path=target / f"result-{width}.png", full_page=True)
        temporary = page.get_by_role("button", name="Open artwork by SingleHit", exact=True)
        retry = temporary.locator("..").get_by_role("button", name="Retry preview")
        expect(retry).to_be_visible()
        now[0] += 11  # The explicit retry starts in a new relay admission window.
        retry.focus()
        page.keyboard.press("Enter")
        recovered = temporary.locator('.artist-preview img[data-loaded="true"]')
        expect(recovered).to_be_visible()
        recovered.evaluate("img => img.decode()")
        expect(retry).to_be_hidden()
        expect(temporary).to_be_focused()
        expect(page.get_by_role("dialog")).to_have_count(0)
        assert visits.count(generated("temporary")) == 2
        assert original("temporary") not in visits
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        expect(page.locator("nav[data-scrolled]")).to_have_count(0)
        page.screenshot(path=target / f"after-retry-{width}.png", full_page=True)
        browser.close()
