from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import Request, Route, expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_picking_another_date_or_leaving_aborts_the_initial_gallery_read(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = gallery_fixture(tmp_path)
    older = Window.on(DAY - timedelta(days=1), "morning")
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute(
            UPSERT,
            Artwork(
                501,
                older.start_ms + 1,
                "Older only",
                media_type="image",
                rating=1,
                availability="available",
            ).columns("fixture", 1),
        )
    manifest = tmp_path / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme=theme,
        )
        errors: list[str] = []
        writes: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "request",
            lambda req: writes.append(req.url) if "/api/app-gallery-seen?" in req.url else None,
        )
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        pending_preferences: list[Route] = []
        page.route(
            "**/api/gallery-display?*", lambda route: pending_preferences.append(route), times=1
        )
        with page.expect_request("**/api/gallery-display?*"):
            page.get_by_role("button", name="Open Daily Gallery").click()
        chooser = page.get_by_label("Archive date")
        period = page.get_by_label("Chicago time")
        show = page.get_by_role("button", name="Show artists")
        expect(show).to_be_disabled()
        expect(page.get_by_label("Gallery view")).to_be_disabled()
        expect(page.locator(".archive-calendar")).to_have_attribute("inert", "")
        chooser.fill(older.day)
        period.select_option("morning")
        assert len(pending_preferences) == 1
        pending_preferences.pop().continue_()
        expect(
            page.get_by_text("Choose Show artists to open the selected archive window.")
        ).to_be_visible()
        expect(chooser).to_have_value(older.day)
        expect(period).to_have_value("morning")
        show.click()
        expect(page.get_by_role("button", name="Open artwork by Older only")).to_be_visible()
        chooser.fill(DAY.isoformat())
        show.click()
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        held: list[Route] = []

        def delay(route: Route) -> None:
            values = httpx.URL(route.request.url).params
            if values.get("day") == older.day and values.get("offset") == "0":
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/app-gallery?*", delay)

        def older_request(request: Request) -> bool:
            return older.day in request.url and "/api/app-gallery?" in request.url

        chooser.fill(older.day)
        with page.expect_request(older_request):
            show.click()
        expect(page.get_by_text("Loading artists…")).to_be_visible()
        with page.expect_event("requestfailed", predicate=older_request) as changed:
            chooser.fill(DAY.isoformat())
            show.click()
        assert changed.value.failure == "net::ERR_ABORTED" and len(held) == 1
        held.pop().abort()
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Older only")).to_have_count(0)

        chooser.fill(older.day)
        with page.expect_request(older_request):
            show.click()
        with page.expect_event("requestfailed", predicate=older_request) as left:
            nav.get_by_role("button", name="App Manager").click()
        assert left.value.failure == "net::ERR_ABORTED" and len(held) == 1
        held.pop().abort()
        expect(page.get_by_role("button", name="Open Daily Gallery")).to_be_visible()
        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        assert not writes and not errors
        browser.close()
