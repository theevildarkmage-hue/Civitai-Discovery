import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.content_mirror import ContentMirror
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import CDN, DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_content_controls_hide_metadata_and_media_until_verified(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET thumbnail=? WHERE id=3", (CDN,))
        db.execute("UPDATE metadata SET creator_id=500 WHERE id=4")
        opening = Window.on(DAY, "morning").start_ms
        db.executemany(
            UPSERT,
            (
                Artwork(
                    ident,
                    opening + ident,
                    "Bulk restricted",
                    creator_id=130,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("synthetic", 1)
                for ident in range(100, 340)
            ),
        )
    checked: list[int] = []
    media_calls: list[str] = []
    release = Event()
    from_account = {
        "__v": 2,
        "hiddenUsers": [{"id": 500, "username": "NewestTie"}],
        "blockedUsers": [],
        "blockedByUsers": [],
        "hiddenImages": [5],
        "hiddenImagesImplicit": [],
        "hiddenTags": [{"id": 601, "name": "Quiet Topic"}],
    }

    def preferences(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        if request.url.path.endswith("hiddenPreferences.getHidden"):
            return envelope(from_account)
        assert request.url.params["batch"] == "1"
        assert release.wait(timeout=6)
        batch = json.loads(request.url.params["input"])
        data = []
        for control in batch.values():
            ident = control["json"]["id"]
            checked.append(ident)
            tags = [{"id": 601, "name": "QUIET TOPIC"}] if ident == 3 or ident >= 100 else []
            data.append({"result": {"data": {"json": tags}}})
        return httpx.Response(200, json=data)

    def upstream(request: httpx.Request) -> httpx.Response:
        media_calls.append(str(request.url))
        return httpx.Response(404)

    mirror = ContentMirror(tmp_path, SocialGateway(credentials, httpx.MockTransport(preferences)))
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as output:
        output.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            content=mirror,
        )

    with (
        mirror.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            content=mirror,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(upstream)),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        panel = page.get_by_role("group", name="Civitai content controls")
        expect(panel.get_by_role("checkbox", name="Apply my tag filters")).to_be_checked()
        expect(
            panel.get_by_role("checkbox", name="Exclude hidden and blocked accounts")
        ).to_be_checked()
        expect(panel.get_by_role("checkbox", name="Exclude hidden artworks")).to_be_checked()
        assert client.put("/api/content-controls", headers={"Origin": app.url}).status_code == 401
        assert (
            client.put(
                "/api/content-controls",
                headers={**app.headers, "Origin": "https://elsewhere.invalid"},
            ).status_code
            == 403
        )
        panel.get_by_role("button", name="Import Civitai content controls").click()
        expect(page.get_by_text("Saved controls are active", exact=False)).to_be_visible()
        artifacts = Path("artifacts/p7/content-controls")
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=artifacts / f"settings-{width}.png", full_page=True)
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(
            page.get_by_text("Discovery hides artwork until its tags are checked.", exact=False)
        ).to_be_visible()
        expect(page.locator(".gallery-card")).to_have_count(0)
        for route in ("/api/app-gallery-artwork", "/api/app-media"):
            assert (
                client.get(
                    route,
                    params={"app_id": "daily-gallery", "artwork": 3, "day": DAY.isoformat()},
                    headers=app.headers,
                ).status_code
                == 404
            )
        assert not media_calls
        page.get_by_role("button", name="Check artwork tags").click()
        expect(page.get_by_text("Checking artwork tags before showing previews.")).to_be_visible()
        release.set()
        expect(page.get_by_role("button", name="Open artwork by DailyTotal")).to_be_visible(
            timeout=15_000
        )
        assert 3 in checked and 4 not in checked and 5 not in checked
        assert set(range(100, 340)) <= set(checked)
        assert len(checked) == len(set(checked))
        for name in ("SingleHit", "NewestTie", "EveningCreator"):
            expect(page.get_by_role("button", name=f"Open artwork by {name}")).to_have_count(0)
        assert not media_calls
        page.screenshot(path=artifacts / f"filtered-{width}.png", full_page=True)
        with archive.write() as db:
            db.execute("UPDATE metadata SET thumbnail=NULL WHERE id=3")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        panel.get_by_role("checkbox", name="Apply my tag filters").uncheck()
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(page.get_by_role("button", name="Open artwork by SingleHit")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by EveningCreator")).to_have_count(0)
        assert not app.services.settings.read().core.apply_tag_filters
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        panel.get_by_role("checkbox", name="Exclude hidden artworks").uncheck()
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(page.get_by_role("button", name="Open artwork by SingleHit")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by EveningCreator")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_have_count(0)
        assert not app.services.settings.read().core.apply_artwork_filters
        page.screenshot(path=artifacts / f"tag-and-image-paused-{width}.png", full_page=True)
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        browser.close()
