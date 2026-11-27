import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.identity_models import CivitaiPermission
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import DAY, gallery_fixture, sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, envelope


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_daily_gallery_collection_consent_selection_and_uncertain_write(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    grants = (False, False)
    rows: list[dict[str, object]] = []
    calls: list[str] = []
    writes: list[dict[str, object]] = []
    uncertain = False

    def credential(owner: int, permission: CivitaiPermission) -> tuple[int, str] | None:
        if owner != OWNER:
            return None
        if permission == "collections_read" and grants[0]:
            return owner, "test-collection-read"
        if permission == "collections_write" and grants[1]:
            return owner, "test-collection-write"
        return None

    def provider(request: httpx.Request) -> httpx.Response:
        procedure = request.url.path.rsplit("/", 1)[-1]
        calls.append(procedure)
        if procedure == "collection.getAllUser":
            assert request.headers["authorization"] == "Bearer test-collection-read"
            return envelope(rows)
        assert procedure == "collection.saveItem"
        assert request.headers["authorization"] == "Bearer test-collection-write"
        writes.append(json.loads(request.content)["json"])
        if uncertain:
            raise httpx.ReadTimeout("Uncertain fixture", request=request)
        return envelope({"status": "added"})

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com"
        assert "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            collections=ArtworkCollections(credential, httpx.MockTransport(provider)),
        )

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as package:
        package.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    content = payload.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_collection_grants=lambda: grants,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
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
        expect(
            page.get_by_text(
                "List your image collections and save artwork when you choose", exact=False
            )
        ).to_be_visible()
        endpoint = f"{app.url}/api/app-artwork-collections"
        params: dict[str, str | float | bool] = {
            "app_id": "daily-gallery",
            "day": DAY.isoformat(),
            "artwork": "1",
        }
        grants = (True, True)
        assert page.request.get(endpoint, params=params).status == 404
        assert not calls
        grants = (False, False)
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        more = page.get_by_label("More actions for DailyTotal")
        dialog = page.get_by_role("dialog", name="Add image to collection")
        target = Path("artifacts/foundation/collections")
        target.mkdir(parents=True, exist_ok=True)

        def open_collection() -> None:
            more.click()
            page.get_by_role("button", name="Add image to collection").click()

        def dismiss() -> None:
            page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
            expect(more).to_be_focused()

        open_collection()
        expect(dialog.get_by_role("status")).to_contain_text("Sign out and back in")
        assert not calls
        dismiss()
        grants = (True, False)
        open_collection()
        expect(dialog.get_by_text("No image collections available.")).to_be_visible()
        page.screenshot(path=target / f"empty-{width}.png")
        dismiss()

        rows = [
            {"id": 17, "name": "Favorites", "read": "Private", "userId": OWNER},
            {"id": 18, "name": "Other account", "read": "Public", "userId": OWNER + 1},
        ]
        open_collection()
        expect(dialog.get_by_role("button", name="Favorites")).to_be_disabled()
        expect(dialog.get_by_text("Sign out and back in", exact=False)).to_be_visible()
        expect(dialog.get_by_text("Other account")).to_have_count(0)
        dismiss()
        grants = (True, True)
        card = page.locator(".artist-card", has=more)
        card.get_by_role("button", name="Browse older artwork").click()
        expect(card.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href", "https://civitai.com/images/1"
        )
        open_collection()
        expect(dialog.get_by_role("button", name="Favorites")).to_be_enabled()
        page.screenshot(path=target / f"choose-{width}.png")
        assert not writes
        dismiss()
        assert page.request.put(endpoint, params=params, data={"collection": 17}).status == 403
        not_visible = page.request.get(endpoint, params={**params, "artwork": "951"})
        assert not_visible.status == 404
        assert not writes
        open_collection()
        dialog.get_by_role("button", name="Favorites").click()
        expect(dialog.get_by_role("status")).to_have_text("Added to Favorites.")
        assert writes == [
            {
                "type": "Image",
                "imageId": 1,
                "collections": [{"collectionId": 17, "userId": OWNER, "read": "Private"}],
                "removeFromCollectionIds": [],
            }
        ]
        dismiss()
        uncertain = True
        open_collection()
        dialog.get_by_role("button", name="Favorites").click()
        expect(dialog.get_by_role("status")).to_contain_text("Could not confirm the save")
        expect(dialog.get_by_role("button", name="Favorites")).to_have_count(0)
        page.screenshot(path=target / f"uncertain-{width}.png")
        assert len(writes) == 2
        dismiss()
        assert not errors
        browser.close()
