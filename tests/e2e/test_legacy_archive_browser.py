import hashlib
import io
import sqlite3
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.state import SettingsStore
from gallery_fixture import sample_image
from legacy_source_fixture import seed_legacy_source
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER

ADDRESS = "/api/legacy-archive"
DAY = "2024-11-03"


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_readonly_v3_import_and_migrated_gallery(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    source = tmp_path / "selected-source.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        seed_legacy_source(db)
        db.execute("UPDATE images SET stats=?", ('{"reactionCount":18,"likeCount":2}',))
        db.commit()
    before = source.read_bytes()
    root = tmp_path / "installation"
    root.mkdir()
    data = DataServices(
        root, SettingsStore(root / "settings.json"), lambda: None, legacy_archive=source
    )
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()
    owner = [OWNER]
    upstream: list[httpx.Request] = []

    def media(request: httpx.Request) -> httpx.Response:
        upstream.append(request)
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            root, services.settings, services.recovery, lambda _: [], ArchiveGallery(data.archive)
        )

    with (
        contextmanager(serve)(
            root,
            fixtures=True,
            fixture_owner=lambda: owner[0],
            data=data,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(root, reg),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as pw,
    ):
        assert api.get(ADDRESS).status_code == 401
        headers = {**app.headers, "Origin": app.url}
        assert (
            api.put(
                ADDRESS,
                headers={**headers, "Origin": "https://example.test"},
                json={"action": "preview"},
            ).status_code
            == 403
        )
        assert (
            api.put(
                ADDRESS, headers=headers, json={"action": "preview", "path": "elsewhere"}
            ).status_code
            == 422
        )

        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            locale="en-US",
            timezone_id="Asia/Tokyo",
            color_scheme=theme,
            has_touch=width == 768,
            service_workers="block",
        )
        shots = Path("artifacts/foundation/legacy-archive")
        shots.mkdir(parents=True, exist_ok=True)
        if width == 1440:
            (shots / "fixture-cover.png").write_bytes(sample_image())
        errors: list[str] = []
        commands: list[object] = []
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
                commands.append(request.post_data_json)
                if request.url.endswith(ADDRESS) and request.method == "PUT"
                else None
            ),
        )

        def capture(state: str) -> None:
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.screenshot(path=shots / f"{state}-{theme}-{width}.png", animations="disabled")

        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        panel = page.get_by_role("region", name="Import a v3 archive")
        preview = panel.get_by_role("button", name="Preview selected archive")
        start = panel.get_by_role("button", name="Import archive metadata")
        stop = panel.get_by_role("button", name="Stop archive import")
        preview.click()
        panel.scroll_into_view_if_needed()
        expect(
            panel.get_by_text(
                "2 verified Chicago periods out of 2. Existing membership will be reused."
            )
        ).to_be_visible()
        expect(panel.get_by_text("Preview ready. No records have been changed.")).to_be_visible()
        capture("preview")
        prepared = api.get(ADDRESS, headers=app.headers).json()
        assert str(source) not in str(prepared)
        ticket = prepared["ticket"]
        assert (
            api.put(
                ADDRESS, headers=headers, json={"action": "migrate", "ticket": ticket}
            ).status_code
            == 409
        )
        owner[0] += 1
        assert api.get(ADDRESS, headers=app.headers).json() == {
            "available": True,
            "phase": "idle",
            "busy": False,
        }
        assert (
            api.put(
                ADDRESS,
                headers=headers,
                json={"action": "migrate", "ticket": ticket, "confirmed": True},
            ).status_code
            == 409
        )
        owner[0] = OWNER

        start.click()
        confirmation = page.get_by_role("dialog", name="Import saved v3 metadata?")
        cancel_dialog = confirmation.get_by_role("button", name="Cancel", exact=True)
        expect(cancel_dialog).to_be_focused()
        capture("confirmation")
        cancel_dialog.click()
        expect(start).to_be_focused()
        assert len(commands) == 1
        assert data.archive.overview()["records"] == 0

        with data.collection.active:
            start.click()
            confirmation.get_by_role("button", name="Confirm archive import").click()
            expect(panel.get_by_text("Staging archive metadata. 0 rows checked.")).to_be_visible()
            capture("running")
            stop.click()
            expect(
                panel.get_by_text("Import stopped. Your archive was not changed.")
            ).to_be_visible()
            capture("canceled")
            assert data.archive.overview()["records"] == 0

        start.click()
        page.clock.install()
        with page.expect_response(
            lambda response: response.url == app.url + ADDRESS and response.request.method == "PUT"
        ) as import_command:
            confirmation.get_by_role("button", name="Confirm archive import").click()
        assert import_command.value.ok
        assert import_command.value.json()["phase"] in ("running", "complete")
        migration = data.legacy_migration
        assert migration is not None and migration.worker is not None
        migration.worker.join(10)
        assert not migration.worker.is_alive(), "The archive import did not finish"
        assert migration.status(OWNER)["phase"] == "complete"
        # Validate the automatic browser poll separately from SQLite staging.
        page.clock.fast_forward(701)
        expect(panel.get_by_text("Archive import complete.", exact=True)).to_be_visible()
        expect(panel.get_by_text("1 added, 0 already present.")).to_be_visible()
        expect(panel.get_by_text("4 feed receipts checked, 1 membership added.")).to_be_visible()
        capture("complete")
        assert data.archive.overview()["records"] == 1
        preview.click()
        expect(panel.get_by_text("This source snapshot is already imported.")).to_be_visible()
        assert data.archive.overview()["records"] == 1
        assert source.read_bytes() == before
        assert not tuple(source.parent.glob(f"{source.name}-*"))
        assert not upstream

        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        artwork = page.get_by_role("button", name="Open artwork by FixtureArtist")
        period = page.get_by_label("Chicago time")
        expect(page.get_by_label("Archive date")).to_have_value(DAY)
        expect(period).to_have_value("all")
        expect(artwork).to_be_visible()
        expect(page.get_by_text("18 reactions", exact=False)).to_be_visible()
        expect(page.locator('.artist-preview img[data-loaded="true"]')).to_have_count(1)
        capture("gallery")
        calendar = page.get_by_role("button", name="Browse archive calendar")
        calendar.click()
        calendar_panel = page.get_by_role("region", name="Choose gallery date")
        expect(calendar_panel.locator(f'[data-calendar-day="{DAY}"]')).to_have_attribute(
            "data-coverage", "saved"
        )
        calendar_panel.get_by_role("button", name="Morning").click()
        expect(period).to_have_value("morning")
        page.get_by_role("button", name="Filters", exact=True).click()
        page.get_by_label("Generation model").select_option("Pony")
        expect(artwork).to_be_visible()
        page.reload()
        expect(page.get_by_label("Archive date")).to_have_value(DAY)
        expect(period).to_have_value("morning")
        expect(artwork).to_be_visible()
        expect(page.get_by_role("button", name="Filters", exact=False)).to_have_text(
            "Filters \u00b7 1"
        )
        assert upstream and all(
            request.url.host == "image.civitai.com" and "authorization" not in request.headers
            for request in upstream
        )
        assert not errors
        browser.close()
