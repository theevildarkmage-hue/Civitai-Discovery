import hashlib
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from action_fixture import ActionProvider
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_gallery_actions_use_an_explicit_permitted_transaction(
    tmp_path: Path, width: int, height: int
) -> None:
    provider = ActionProvider()
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET creator_id=? WHERE id IN (1,2)", (provider.creator,))
    service = GalleryActions(ActionWire(credentials, httpx.MockTransport(provider)))
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as output:
        output.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    prebuilt = package.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            actions=service,
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        params = {"app_id": "daily-gallery", "day": DAY.isoformat(), "artwork": "2"}
        endpoint = "/api/app-gallery-actions"
        assert client.get(endpoint, params=params).status_code == 401
        assert client.get(endpoint, params=params, headers=app.headers).status_code == 404
        assert (
            client.put(
                endpoint,
                params=params,
                headers={**app.headers, "Origin": "http://elsewhere.invalid"},
                json={"kind": "follow", "desired": True},
            ).status_code
            == 403
        )
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Follow creators and set reactions when you choose", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        assert (
            client.get(endpoint, params={**params, "artwork": "7"}, headers=app.headers).status_code
            == 404
        )
        page.get_by_role("button", name="Open artwork by DailyTotal").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Collection record 2", exact=False)).to_be_visible()
        assert not provider.calls
        dialog.get_by_role("button", name="Load account actions").click()
        expect(dialog.get_by_role("button", name="Follow creator", exact=True)).to_be_visible()
        assert not provider.writes
        dialog.get_by_role("button", name="Follow creator", exact=True).click()
        expect(dialog.get_by_role("button", name="Unfollow creator")).to_be_focused()
        assert provider.writes == ["user.toggleFollow"]
        heart = dialog.get_by_role("button", name="Heart", exact=True)
        if width == 768:
            provider.interrupt = True
        heart.click()
        if width == 768:
            expect(dialog.get_by_text("Could not confirm the result.", exact=False)).to_be_visible()
            expect(dialog.get_by_role("button", name="Reload account actions")).to_be_focused()
            assert provider.writes == ["user.toggleFollow", "reaction.toggle"]
            dialog.get_by_role("button", name="Reload account actions").click()
        expect(heart).to_have_attribute("aria-pressed", "true")
        assert provider.writes == ["user.toggleFollow", "reaction.toggle"]
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        screenshots = Path("artifacts/p7/gallery-actions")
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screenshots / f"actions-{width}.png")
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="Open artwork by DailyTotal")).to_be_focused()
        artist = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by DailyTotal")
        )
        neighbor = page.locator(".artist-card").first
        resting_height = neighbor.evaluate("card => card.getBoundingClientRect().height")
        account_toggle = artist.get_by_role("button", name="Follow or react")
        account_toggle.click()
        drawer = artist.get_by_role("region", name="Civitai account actions")
        expect(drawer.get_by_role("button", name="Heart", exact=True)).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(drawer.get_by_role("button", name="Unfollow creator")).to_be_visible()
        assert provider.writes == ["user.toggleFollow", "reaction.toggle"]
        page.screenshot(path=screenshots / f"inline-{width}.png")
        assert (
            abs(neighbor.evaluate("card => card.getBoundingClientRect().height") - resting_height)
            <= 1
        )
        artist.screenshot(path=screenshots / f"inline-card-{width}.png")
        drawer.get_by_role("button", name="Unfollow creator").click()
        if width == 768:
            expect(drawer.get_by_text("Could not confirm the result.", exact=False)).to_be_visible()
            assert provider.writes == ["user.toggleFollow", "reaction.toggle", "user.toggleFollow"]
            drawer.get_by_role("button", name="Reload account actions").click()
        expect(drawer.get_by_role("button", name="Follow creator", exact=True)).to_be_focused()
        assert provider.writes == ["user.toggleFollow", "reaction.toggle", "user.toggleFollow"]
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        expect(account_toggle).to_be_focused()
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Disable Daily Gallery").click()
        expect(page.get_by_role("button", name="Enable Daily Gallery")).to_be_visible()
        assert client.get(endpoint, params=params, headers=app.headers).status_code == 404
        assert not errors
        browser.close()
