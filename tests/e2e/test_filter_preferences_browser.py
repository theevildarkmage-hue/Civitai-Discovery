from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from gallery_fixture import DAY
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_media_choice_survives_a_new_client_and_model_limit_is_explicit(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    window = Window.on(DAY, "morning")
    archive.queue((window,), ratings=(1, 2))
    names = [f"Fixture model {i:02}" for i in range(1, 22)]
    with archive.write() as db:
        db.execute("UPDATE feeds SET status='complete'")
        db.executemany(
            UPSERT,
            [
                Artwork(
                    i,
                    window.start_ms + i,
                    f"Fixture artist {i:02}",
                    media_type="video" if i == 21 else "image",
                    rating=1,
                    availability="available",
                    base_model=name,
                    reactions=100 - i,
                ).columns("selection-fixture", 1)
                for i, name in enumerate(names, 1)
            ],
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
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as playwright,
    ):
        path = "/api/gallery-display?app_id=daily-gallery"
        assert api.get(path).status_code == 401
        assert api.get(path, headers=app.headers).status_code == 404
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme=theme,
        )
        failures: list[str] = []
        page.on("pageerror", lambda error: failures.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        assert api.get(path, headers=app.headers).json() == {"media": "all", "saved": False}
        assert api.put(path, json={"media": "video"}, headers=app.headers).status_code == 403
        origin = {**app.headers, "Origin": app.url}
        assert api.put(path, json={"media": "unknown"}, headers=origin).status_code == 422
        endpoint = "/api/app-gallery"
        filters = [("app_id", "daily-gallery"), ("day", DAY.isoformat()), ("segment", "morning")]
        accepted = api.get(
            endpoint,
            params=[*filters, *(("model", name) for name in names[:20])],
            headers=app.headers,
        )
        assert accepted.is_success and accepted.json()["selectedModels"] == names[:20]
        assert (
            api.get(
                endpoint,
                params=[*filters, *(("model", name) for name in names)],
                headers=app.headers,
            ).status_code
            == 422
        )

        page.get_by_role("button", name="Open Daily Gallery").click()
        cards = page.locator(".artist-card")
        expect(cards).to_have_count(12)
        page.get_by_role("button", name="Filters", exact=True).click()
        picker = page.get_by_role("listbox", name="Generation model", exact=True)
        find = page.get_by_label("Find a model", exact=True)
        find.fill("21")
        expect(picker.get_by_role("option", name="Fixture model 21", exact=True)).to_have_count(1)
        expect(picker.get_by_role("option", name="Fixture model 01", exact=True)).to_have_count(0)
        find.fill("not stored")
        expect(page.get_by_text("No model labels match this search.")).to_be_visible()
        find.clear()
        picker.select_option(names[:20])
        expect(page.get_by_role("button", name="Filters · 20", exact=True)).to_be_visible()
        expect(page.get_by_text("20 artists · 20 images · showing 12", exact=False)).to_be_visible()
        picker.select_option(names)
        expect(
            page.get_by_text("Choose at most 20 models. Your selection is unchanged.")
        ).to_be_visible()
        assert (
            picker.evaluate("el => Array.from(el.selectedOptions, option => option.value)")
            == names[:20]
        )
        page.get_by_role("button", name="Clear model selection", exact=True).click()
        expect(page.get_by_role("button", name="Filters", exact=True)).to_be_visible()
        expect(page.get_by_text("21 artists · 20 images · 1 video", exact=False)).to_be_visible()

        media = page.get_by_role("combobox", name="Media type", exact=True)
        media.select_option("video")
        expect(cards.locator(".artist-stage strong")).to_have_text(["Fixture artist 21"])
        assert api.get(path, headers=app.headers).json() == {"media": "video", "saved": True}
        assert api.put(
            path, json={"media": "image", "if_missing": True}, headers=origin
        ).json() == {"media": "video", "saved": True}

        date = page.get_by_label("Archive date")
        date.fill("2024-11-04")
        media.select_option("all")
        expect(cards).to_have_count(12)
        expect(date).to_have_value("2024-11-04")
        date.fill(DAY.isoformat())
        media.select_option("video")
        expect(cards.locator(".artist-stage strong")).to_have_text(["Fixture artist 21"])

        def failed_save(route: Route) -> None:
            if route.request.method == "PUT":
                route.fulfill(status=503, json={"detail": "Fixture settings unavailable."})
            else:
                route.continue_()

        page.route("**/api/gallery-display?*", failed_save)
        media.select_option("image")
        expect(
            page.get_by_text("The media choice could not be saved.", exact=False)
        ).to_be_visible()
        expect(media).to_have_value("video")
        expect(cards).to_have_count(1)
        page.unroute("**/api/gallery-display?*", failed_save)
        assert app.services.settings.read().gallery_media == {"daily-gallery": "video"}

        other = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme=theme,
        )
        other.goto(app.url)
        other.get_by_role("navigation").get_by_role(
            "button", name="Daily Gallery", exact=True
        ).click()
        expect(other.locator(".artist-stage strong")).to_have_text(["Fixture artist 21"])
        other.get_by_role("button", name="Filters · 1", exact=True).click()
        expect(other.get_by_role("combobox", name="Media type", exact=True)).to_have_value("video")
        art = Path("artifacts/foundation/filter-preferences")
        art.mkdir(parents=True, exist_ok=True)
        other.screenshot(path=art / f"reopened-{theme}-{width}.png")
        assert not failures
        browser.close()

    # A separate app process reopens the same validated setting without browser storage.
    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as restarted,
        httpx.Client(base_url=restarted.url, trust_env=False) as api,
    ):
        assert api.get(path, headers=restarted.headers).json() == {"media": "video", "saved": True}
