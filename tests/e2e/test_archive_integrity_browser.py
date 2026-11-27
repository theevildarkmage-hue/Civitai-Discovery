import hashlib
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from archive_integrity_fixture import corrupt_segment
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.state import SettingsStore
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER

ADDRESS = "/api/data/integrity"


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_storage_repairs_one_bad_half_without_deleting_artwork(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    morning, _ = corrupt_segment(data.archive)
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(data.archive),
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            data=data,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as pw,
    ):
        scope = {"day": morning.day, "segment": "morning"}
        headers = {**app.headers, "Origin": app.url}
        assert api.get(ADDRESS, params=scope).status_code == 401
        assert api.put(ADDRESS, headers=headers, json=scope).status_code == 422
        assert api.put(ADDRESS, headers=headers, json={**scope, "confirmed": 1}).status_code == 422
        assert (
            api.put(
                ADDRESS,
                headers={**headers, "Origin": "https://example.test"},
                json={**scope, "confirmed": True},
            ).status_code
            == 403
        )
        with data.collection.active:
            denied = api.put(ADDRESS, headers=headers, json={**scope, "confirmed": True})
            assert denied.status_code == 409
        app.services.recovery.set_safe_mode(True)
        assert api.get(ADDRESS, params=scope, headers=app.headers).status_code == 200
        safe_mode = api.put(ADDRESS, headers=headers, json={**scope, "confirmed": True})
        assert safe_mode.status_code == 409 and "disabled in Safe Mode" in safe_mode.text
        app.services.recovery.set_safe_mode(False)
        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            locale="en-US",
            color_scheme=theme,
            has_touch=width == 768,
            service_workers="block",
        )
        errors: list[str] = []
        writes: list[object] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "console",
            lambda message: errors.append(message.text) if message.type == "error" else None,
        )
        page.on(
            "requestfailed",
            lambda request: (
                errors.append(request.failure or "request failed")
                if request.failure != "net::ERR_ABORTED"
                else None
            ),
        )
        page.on(
            "response",
            lambda response: (
                errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                else None
            ),
        )
        page.on(
            "request",
            lambda request: (
                writes.append(request.post_data_json)
                if request.url.endswith(ADDRESS) and request.method == "PUT"
                else None
            ),
        )

        shots = Path("artifacts/foundation/archive-integrity")
        shots.mkdir(parents=True, exist_ok=True)

        def capture(name: str) -> None:
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.screenshot(path=shots / f"{name}-{theme}-{width}.png", animations="disabled")

        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        expect(
            page.get_by_text("A saved period has incorrect Chicago boundaries.", exact=False)
        ).to_be_visible()
        panel = page.get_by_role("region", name="Archive integrity")
        panel.get_by_label("Archive check date").fill(morning.day)
        panel.get_by_label("Archive check period").select_option("morning")
        review = panel.get_by_role("button", name="Check selected archive")
        repair = panel.get_by_role("button", name="Repair saved memberships")
        review.click()
        expect(
            panel.get_by_text("Archive discrepancies found. No records have been changed.")
        ).to_be_visible()
        expect(panel.get_by_text("1 invalid link. 1 link missing.", exact=False)).to_be_visible()
        panel.scroll_into_view_if_needed()
        capture("review")
        repair.click()
        dialog = page.get_by_role("dialog", name="Repair the selected archive?")
        cancel = dialog.get_by_role("button", name="Cancel", exact=True)
        expect(cancel).to_be_focused()
        capture("confirm")
        cancel.click()
        expect(repair).to_be_focused()
        assert not writes
        repair.click()
        dialog.get_by_role("button", name="Confirm archive repair").click()
        expect(
            panel.get_by_text("Archive memberships repaired. No artwork was deleted.")
        ).to_be_visible()
        expect(
            panel.get_by_text("Coverage reopened for verification.", exact=False)
        ).to_be_visible()
        expect(review).to_be_focused()
        capture("repaired")
        assert writes == [{**scope, "confirmed": True}]
        review.click()
        expect(
            panel.get_by_text("Saved memberships and period boundaries match.", exact=False)
        ).to_be_visible()
        expect(repair).to_be_hidden()

        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        date = page.get_by_label("Archive date")
        date.fill(morning.day)
        page.get_by_label("Chicago time").select_option("morning")
        page.get_by_role("button", name="Show artists", exact=True).click()
        expect(page.get_by_role("button", name="Open artwork by Fixture Creator 1")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Fixture Creator 2")).to_have_count(
            0
        )
        expect(page.get_by_text("Archive coverage is partial", exact=False)).to_be_visible()
        capture("gallery-rebuild-option")
        page.get_by_role("button", name="Hide build setup", exact=True).click()
        expect(page.get_by_role("button", name="Open artwork by Fixture Creator 1")).to_be_visible()
        capture("gallery")
        assert data.archive.overview()["records"] == 2
        assert not errors
        browser.close()
