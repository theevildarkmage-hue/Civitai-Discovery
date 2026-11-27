from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import CDN, gallery_fixture, sample_image
from identity_harness import MEMBER, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_previous_enrollment_keeps_the_gallery_when_hosted_services_are_down(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    fake = ProviderFixture()
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL WHERE media_type='video'")
    manifest = tmp_path / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
        )

    def thumbnail(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == CDN and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    shots = Path("artifacts/foundation/enrolled-gallery-outage")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            module_factory=registry,
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=False
            ),
            media=MediaRelay(httpx.MockTransport(thumbnail)),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            service_workers="block",
        )
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(error.message))

        def route_browser(route: Route) -> None:
            address = route.request.url
            if address.startswith(AUTH + "/authorize?"):
                state, code = fake.issue_code(address)
                route.fulfill(
                    status=302,
                    headers={
                        "Location": app.url
                        + "/oauth/callback?"
                        + urlencode({"state": state, "code": code}),
                    },
                )
                return
            assert address.startswith(app.url + "/"), "Unexpected browser destination"
            route.continue_()

        page.route("**/*", route_browser)
        page.goto(app.url)
        page.get_by_role("button", name="Sign in with Civitai").click()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        assert fake.enrolled == {MEMBER} and fake.code_redeems == 1
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        card = page.get_by_role("button", name="Open artwork by DailyTotal")
        expect(card).to_be_visible()
        page.clock.install()
        fake.cloud_down = True
        fake.clock += 901
        page.reload()
        offline = page.get_by_text("Community is unavailable.", exact=False)
        expect(offline).to_be_visible()
        expect(card).to_be_visible()
        view = page.locator(".artist-card", has=card)
        older = view.get_by_role("button", name="Browse older artwork")
        older.click()
        expect(view.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href",
            "https://civitai.com/images/1",
        )
        cover = view.locator(".artist-preview img")
        cover.evaluate("image => image.decode()")
        assert cover.evaluate("image => image.naturalWidth") > 0
        selected = view.element_handle()
        assert selected
        page.screenshot(path=shots / f"available-offline-{width}.png")
        verified = page.request.get(app.url + "/api/bootstrap").json()
        assert verified["authenticated"] and verified["cloud"] == "unavailable"
        fake.clock += 36
        fake.cloud_down = False
        page.clock.fast_forward(36_001)
        expect(offline).to_be_hidden()
        expect(card).to_be_visible()
        assert selected.evaluate("node => node.isConnected")
        expect(view.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href",
            "https://civitai.com/images/1",
        )
        assert fake.code_redeems == 1 and fake.enrolled == {MEMBER}
        page.screenshot(path=shots / f"available-recovered-{width}.png")
        fake.denied = True
        fake.clock += 901
        page.reload()
        expect(
            page.get_by_text("Your verification expired or was revoked.", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        assert page.request.get(app.url + "/api/app-gallery?app_id=daily-gallery").status == 401
        assert page.request.get(app.url + "/api/settings").status == 401
        page.screenshot(path=shots / f"verified-denial-{width}.png")
        assert not problems, problems
        browser.close()
