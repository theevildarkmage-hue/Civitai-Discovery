import base64
import hashlib
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import ListingGateway
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, DAY, gallery_fixture, sample_image, wait_for_playback
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials

VIDEO = "https://image.civitai.com/fixture/stage/original=true/sample.webm"
GENERATED = (
    "https://image.civitai.com/fixture/stage/anim=false,transcode=true,width=768/sample.webm"
)
HINT = "https://image.civitai.com/fixture/still/anim=false,optimized=true/still.png"
BOUNDED = HINT.replace("/still.png", ",width=768/still.png")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_listing_still_is_optional_scoped_and_does_not_requery_listing(
    tmp_path: Path, width: int, height: int
) -> None:
    records: list[str] = []
    stills: list[str] = []
    plays: list[str] = []
    owner = [OWNER]
    reject_hint = False
    relay_clock = [1.0]
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def listing(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and "cookie" not in request.headers
        records.append(request.url.params["browsingLevel"])
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": 4,
                        "type": "video",
                        "url": VIDEO,
                        "thumbnail": {"url": HINT},
                        "createdAt": "2024-11-03T05:10:00Z",
                        "browsingLevel": 1,
                    }
                ],
                "metadata": {},
            },
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        source = str(request.url)
        if source == VIDEO:
            plays.append(source)
            return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
        if source in (BOUNDED, GENERATED):
            stills.append(source)
            assert "range" not in request.headers
            if source == BOUNDED and reject_hint:
                return httpx.Response(410)
        else:
            assert source == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    gateway = ListingGateway(credentials, engine=httpx.MockTransport(listing))
    assert gateway.fetch(1, None, Event()).rows[0].thumbnail == VIDEO
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET media_type='video',thumbnail=? WHERE id=4", (VIDEO,))
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: owner[0],
            module_factory=registry,
            media=MediaRelay(
                httpx.MockTransport(media),
                lambda: relay_clock[0],
                poster_hints=gateway.poster_hints,
            ),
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
        page.on("pageerror", lambda error: errors.append(error.message))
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
        card = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by NewestTie")
        )
        still = card.locator(".artist-preview img")
        expect(still).to_have_attribute("data-loaded", "true")
        assert stills == [BOUNDED] and records == ["1"] and not plays
        source = still.get_attribute("src", timeout=3000)
        assert source is not None and source.startswith("/api/app-media?")
        shots = Path("artifacts/foundation/listing-posters")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"hint-{width}.png")

        reject_hint = True
        relay_clock[0] += 11
        page.reload()
        expect(still).to_have_attribute("data-loaded", "true")
        assert stills == [BOUNDED, BOUNDED, GENERATED]
        card.get_by_role("button", name="Play video on card").click()
        wait_for_playback(card.locator(".artist-preview video"))
        assert plays == [VIDEO] and records == ["1"]
        page.screenshot(path=shots / f"generated-fallback-{width}.png")

        owner[0] += 1
        relay_clock[0] += 11
        url = f"{app.url}/api/app-media?app_id=daily-gallery&day={DAY}&artwork=4&poster=true"
        replay = page.request.get(url)
        assert replay.ok and stills == [BOUNDED, BOUNDED, GENERATED, GENERATED]
        denied = page.request.get(url.replace("artwork=4", "artwork=7"))
        assert denied.status == 404 and records == ["1"]
        assert not errors
        browser.close()
