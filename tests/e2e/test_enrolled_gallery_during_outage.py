from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit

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

    busy_cover = "https://image.civitai.com/fixture/held-cover.png"
    cover_started, release_cover = Event(), Event()

    def thumbnail(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if str(request.url) == busy_cover:
            cover_started.set()
            assert release_cover.wait(8), "Cover contention was not released"
        else:
            assert str(request.url) == CDN
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    relay = MediaRelay(httpx.MockTransport(thumbnail))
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
            media=relay,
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
        moved_cover_statuses: list[int] = []

        def is_moved_cover(address: str) -> bool:
            parsed = urlsplit(address)
            query = parse_qs(parsed.query)
            return (
                parsed.path == "/api/app-media"
                and query.get("artwork") == ["1"]
                and query.get("cover") == ["true"]
            )

        page.on(
            "response",
            lambda response: (
                moved_cover_statuses.append(response.status)
                if is_moved_cover(response.url)
                else None
            ),
        )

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
        fake.cloud_down = True
        fake.clock += 901
        page.reload()
        offline = page.get_by_text("Community is unavailable.", exact=False)
        expect(offline).to_be_visible()
        expect(card).to_be_visible()
        view = page.locator(".artist-card", has=card)
        expect(page.locator('.artist-preview img[data-loaded="true"]')).to_have_count(3)
        older = view.get_by_role("button", name="Browse older artwork")
        with ThreadPoolExecutor(max_workers=1) as workers:
            held = workers.submit(relay.read, "daily-gallery", busy_cover, "image", None, True)
            try:
                assert cover_started.wait(3)
                with page.expect_response(lambda response: is_moved_cover(response.url)) as paced:
                    older.click()
                assert paced.value.status == 429
                assert paced.value.headers["server-timing"] == "cad-cover-wait;dur=350"
            finally:
                release_cover.set()
            assert held.result(timeout=3).status == 200
        expect(view.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href",
            "https://civitai.com/images/1",
        )
        cover = view.locator('.artist-preview img[data-loaded="true"]')
        try:
            expect(cover).to_be_visible()
        except AssertionError as error:
            marks = page.evaluate("""() => performance.getEntriesByType('resource')
                .filter(entry => new URL(entry.name).searchParams.get('artwork') === '1')
                .map(entry => [entry.responseStatus, entry.startTime,
                    entry.serverTiming.map(mark => [mark.name, mark.duration])])""")
            raise AssertionError(
                f"Moved cover outcomes {moved_cover_statuses}, marks {marks}"
            ) from error
        cover.evaluate("image => image.decode()")
        assert cover.evaluate("image => image.naturalWidth") > 0
        assert moved_cover_statuses == [429, 200]
        selected = view.element_handle()
        assert selected
        page.screenshot(path=shots / f"available-offline-{width}.png")
        verified = page.request.get(app.url + "/api/bootstrap").json()
        assert verified["authenticated"] and verified["cloud"] == "unavailable"
        fake.clock += 36
        fake.cloud_down = False
        expect(offline).to_be_hidden(timeout=42_000)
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
