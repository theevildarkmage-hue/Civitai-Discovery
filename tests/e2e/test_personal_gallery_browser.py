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
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, personal_archive, provider


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_private_gallery_views_are_opt_in_and_preserve_page_order(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = personal_archive(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        package.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    prebuilt = output.getvalue()
    let_provider_finish = Event()
    requests: list[httpx.Request] = []
    fixture_response = provider(requests)
    now = [1700000000]

    def wire(request: httpx.Request) -> httpx.Response:
        assert let_provider_finish.wait(timeout=5)
        return fixture_response(request)

    personal = SocialSnapshots(
        tmp_path / "social-signals.json",
        SocialGateway(credentials, httpx.MockTransport(wire)),
        clock=lambda: now[0],
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            personal,
        )

    with (
        personal.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        endpoint = "/api/app-gallery-personal?app_id=daily-gallery"
        assert client.get(endpoint).status_code == 401
        assert client.get(endpoint, headers=app.headers).status_code == 404
        assert (
            client.put(
                endpoint, headers={**app.headers, "Origin": "http://elsewhere.invalid"}
            ).status_code
            == 403
        )

        chromium = playwright.chromium.launch()
        page = chromium.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response",
            lambda result: errors.append(str(result.status)) if result.status >= 400 else None,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Use your saved follows and reactions to rank artists", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        view = page.get_by_label("Gallery view")
        first = page.locator(".gallery-card").first
        expect(first).to_have_accessible_name("Open artwork by NewestTie")
        view.select_option("followed")
        expect(page.get_by_text("Import your follows and reactions", exact=False)).to_be_visible()
        assert not requests
        artifacts = Path("artifacts/p7/personal-gallery")
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=artifacts / f"before-import-{width}.png", full_page=True)
        page.get_by_role("button", name="Import follows and reactions").click()
        expect(page.get_by_text("Reading your follows and reactions", exact=False)).to_be_visible()
        let_provider_finish.set()
        expect(page.get_by_text("Using your saved follows and reactions.")).to_be_visible()
        expect(first).to_have_accessible_name("Open artwork by Extra 10")
        expect(page.locator(".gallery-card").nth(1)).to_have_accessible_name(
            "Open artwork by Former Spelling"
        )
        expect(page.locator(".gallery-card").nth(2)).to_have_accessible_name(
            "Open artwork by Legacy Alias"
        )
        expect(page.locator(".gallery-card").nth(3)).to_have_accessible_name(
            "Open artwork by Extra 12"
        )
        assert len(requests) == 2
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=artifacts / f"followed-{width}.png", full_page=True)

        view.select_option("new")
        expect(first).to_have_accessible_name("Open artwork by NewestTie")
        assert page.get_by_role("button", name="Open artwork by Extra 10").count() == 0
        assert page.get_by_role("button", name="Open artwork by Former Spelling").count() == 0
        assert page.get_by_role("button", name="Open artwork by Extra 12").count() == 0
        assert page.get_by_role("button", name="Open artwork by Legacy Alias").count() == 0
        page.screenshot(path=artifacts / f"new-{width}.png", full_page=True)
        page.get_by_role("button", name="Next page").click()
        expect(first).to_have_accessible_name("Open artwork by Extra 13")
        expect(page.get_by_role("button", name="Next page")).to_have_count(0)
        page.get_by_role("button", name="Previous page").click()
        expect(first).to_have_accessible_name("Open artwork by NewestTie")
        assert len(requests) == 2

        if width == 768:
            old = client.get(endpoint, headers=app.headers).json()["generation"]
            now[0] += 20
            let_provider_finish.clear()
            page.get_by_role("button", name="Refresh follows and reactions").click()
            expect(
                page.get_by_text("Reading your follows and reactions", exact=False)
            ).to_be_visible()
            let_provider_finish.set()
            expect(page.get_by_text("Using your saved follows and reactions.")).to_be_visible()
            assert client.get(endpoint, headers=app.headers).json()["generation"] != old
            assert (
                client.get(
                    "/api/app-gallery",
                    params={
                        "app_id": "daily-gallery",
                        "view": "new",
                        "offset": 12,
                        "generation": old,
                    },
                    headers=app.headers,
                ).status_code
                == 409
            )

        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Disable Daily Gallery").click()
        expect(page.get_by_role("button", name="Enable Daily Gallery")).to_be_visible()
        assert client.get(endpoint, headers=app.headers).status_code == 404
        assert not errors
        chromium.close()
