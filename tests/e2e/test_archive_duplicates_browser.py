from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.state import CaptureUpdate, SettingsStore
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_storage_duplicate_signal_is_local_and_respects_current_policy(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate.model_validate(
            {
                "revision": settings.read().revision,
                "values": {"enabled": False, "hours": 12, "coverage": "safe", "minute": None},
            }
        )
    )
    data = DataServices(tmp_path, settings, lambda: None)
    first, second = date(2026, 8, 23), date(2026, 8, 24)
    dawn = Window.on(first, "morning").start_ms
    later = Window.on(second, "morning").start_ms
    shared = "UcPPx|WB_N%Mn-oftRWB%Mxbt7WVxuRjWBt7"
    with data.archive.write() as db:
        records = [
            (1, dawn, "CreatorA", shared, 1),
            (2, dawn + 1, "CreatorB", shared, 2),
            (3, dawn + 2, "CreatorC", "different-hash", 1),
            (4, dawn + 3, "NoHash", None, 1),
            (5, later, "CreatorA", shared, 1),
            (6, dawn + 4, "Restricted", shared, 16),
        ]
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    stamp,
                    creator,
                    media_type="image",
                    rating=rating,
                    availability="available",
                    visual_hash=visual,
                    width=1024,
                    height=1209,
                ).columns("fixture", 1)
                for ident, stamp, creator, visual, rating in records
            ],
        )

    def factory(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(data.archive),
        )

    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, data=data, module_factory=factory
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as pw,
    ):
        endpoint = "/api/data/duplicates"
        assert api.get(endpoint).status_code == 401
        assert (
            api.get(endpoint, params={"day": "2099-01-01"}, headers=app.headers).status_code == 422
        )
        browser = pw.chromium.launch()
        page = browser.new_page(
            extra_http_headers=app.headers,
            viewport={"width": width, "height": height},
            has_touch=width == 768,
            color_scheme=theme,
        )
        reads: list[str] = []
        issues: list[str] = []
        page.on("pageerror", lambda err: issues.append(err.message))
        page.on(
            "response",
            lambda result: issues.append(f"HTTP {result.status}") if result.status >= 400 else None,
        )
        page.on(
            "request",
            lambda request: (
                reads.append(request.url)
                if endpoint in request.url
                else issues.append("Unexpected external traffic")
                if not request.url.startswith(app.url)
                else None
            ),
        )
        page.goto(app.url)

        def page_menu(name: str) -> None:
            page.get_by_role("button", name="Account menu").click()
            page.get_by_role("button", name=name, exact=True).click()

        page_menu("Storage")
        report = page.get_by_role("region", name="Duplicate artwork signals")
        submit = report.get_by_role("button", name="Check saved hashes")
        expect(submit).to_be_visible()
        assert not reads
        submit.click()
        expect(report.get_by_text("4 of 5 eligible artworks (80%)", exact=False)).to_be_visible()
        expect(report.get_by_text("Across different Chicago days")).to_be_visible()
        assert len(reads) == 1
        report.get_by_label("Report date (optional)").fill(first.isoformat())
        report.get_by_label("Duplicate report period").select_option("morning")
        submit.click()
        expect(report.get_by_text("3 of 4 eligible artworks (75%)", exact=False)).to_be_visible()
        expect(report.locator("dd")).to_have_text(["1", "1", "1", "0"])
        artifact = Path("artifacts/foundation/archive-metadata")
        artifact.mkdir(parents=True, exist_ok=True)
        report.scroll_into_view_if_needed()
        page.screenshot(path=artifact / f"duplicates-{theme}-{width}.png")
        report.screenshot(path=artifact / f"duplicate-panel-{theme}-{width}.png")

        page_menu("Settings")
        expect(page.get_by_role("button", name="Save settings")).to_be_enabled()
        page.get_by_role("checkbox", name="PG-13", exact=True).uncheck()
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        assert api.get("/api/settings", headers=app.headers).json()["values"][
            "preview_ratings"
        ] == ["PG"]
        page_menu("Storage")
        expect(report.get_by_text("3 of 4 eligible artworks", exact=False)).to_have_count(0)
        submit.click()
        expect(report.get_by_text("2 of 3 eligible artworks", exact=False)).to_be_visible()
        expect(report.locator("dd")).to_have_text(["0", "0", "0", "0"])
        assert len(reads) == 3 and not issues
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        browser.close()
