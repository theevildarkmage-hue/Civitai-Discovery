import hashlib
import io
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
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_generation_model_applies_to_cover_counts_and_carousel(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET base_model='MiniMax H3YuE2-3B' WHERE id=1")
        db.execute("UPDATE metadata SET base_model='Illustrious' WHERE id=2")
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as zip_file:
        zip_file.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = body.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    def upstream(_: httpx.Request) -> httpx.Response:
        raise AssertionError("Filtered media must not contact the provider.")

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(upstream)),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        page.get_by_role("button", name="Filters", exact=True).click()
        selector = page.get_by_label("Generation model")
        expect(selector).to_be_visible()
        selector.select_option("YuE2-3B")
        expect(page.locator(".gallery-card")).to_have_count(1)
        expect(page.get_by_text("60 reactions", exact=False)).to_be_visible()
        target = Path("artifacts/p7/model-filter")
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=target / f"single-{width}.png", full_page=True)
        page.get_by_role("button", name="Open artwork by DAILYTOTAL", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Collection record 1", exact=False)).to_be_visible()
        expect(dialog.get_by_role("button", name="Newer artwork")).to_be_disabled()
        expect(dialog.get_by_role("button", name="Older artwork")).to_be_disabled()
        for endpoint in ("/api/app-gallery-artwork", "/api/app-media"):
            result = client.get(
                endpoint,
                params={
                    "app_id": "daily-gallery",
                    "artwork": 2,
                    "day": DAY.isoformat(),
                    "model": "YuE2-3B",
                },
                headers=app.headers,
            )
            assert result.status_code == 404
        carousel: dict[str, str | int] = {
            "app_id": "daily-gallery",
            "artwork": 1,
            "day": DAY.isoformat(),
            "model": "YuE2-3B",
        }
        endpoint = "/api/app-gallery-artwork"
        wrap = client.get(endpoint, params={**carousel, "step": "newer"}, headers=app.headers)
        assert wrap.status_code == 200 and wrap.json()["id"] == 1
        invalid: tuple[tuple[dict[str, str | int], int], ...] = (
            ({"position": 2}, 404),
            ({"artwork": 2, "step": "newer"}, 404),
            ({"position": 0}, 422),
            ({"position": 1, "step": "older"}, 422),
        )
        for changes, status in invalid:
            rejected = client.get(endpoint, params={**carousel, **changes}, headers=app.headers)
            assert rejected.status_code == status
        page.keyboard.press("Escape")

        selector.select_option(["Illustrious", "YuE2-3B"])
        expect(page.locator(".gallery-card")).to_have_count(1)
        expect(page.get_by_text("120 reactions", exact=False)).to_be_visible()
        results = client.get(
            "/api/app-gallery",
            params=[
                ("app_id", "daily-gallery"),
                ("day", DAY.isoformat()),
                ("model", "YuE2-3B"),
                ("model", "Illustrious"),
            ],
            headers=app.headers,
        ).json()
        assert results["selectedModels"] == ["Illustrious", "YuE2-3B"]
        assert results["cards"][0]["id"] == 2 and results["cards"][0]["works"] == 2
        page.screenshot(path=target / f"multiple-{width}.png", full_page=True)
        selector.select_option("")
        expect(page.locator(".gallery-card")).to_have_count(12)
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        browser.close()
