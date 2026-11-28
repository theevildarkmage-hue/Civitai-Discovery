import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import pytest
from conftest import serve
from discovery_core.archive import CHICAGO, Artwork, Window
from discovery_core.civitai_gateway import Page
from discovery_core.data_http import DataServices
from discovery_core.state import SettingsStore
from playwright.sync_api import Request, Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p4/storage")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_storage_workflow(tmp_path: Path, width: int, height: int) -> None:
    yesterday = datetime.now(CHICAGO).date() - timedelta(days=1)
    window = Window.on(yesterday, "morning")
    pause_source = Event()

    def page_source(level: int, cursor: str | None, cancel: Event) -> Page:
        assert cursor is None
        if not pause_source.wait(8) or cancel.is_set():
            return Page((), None, covered=False)
        return Page(
            (
                Artwork(10 + level, window.start_ms + 1, rating=level),
                Artwork(300 + level, window.start_ms - 1, rating=level),
            ),
            None,
        )

    services = DataServices(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        lambda: (12, "fixture-grant"),
        page_source,
    )
    services.archive.mark_trigger(int(time.time()))
    started = contextmanager(serve)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        started(tmp_path, fixtures=True, data=services) as app,
        sync_playwright() as browser_context,
    ):
        browser = browser_context.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            service_workers="block",
        )
        failures: list[str] = []

        def local_only(route: Route) -> None:
            if route.request.url.startswith(app.url + "/"):
                route.continue_()
            else:
                failures.append("Unexpected non-loopback request")
                route.abort()

        page.route("**/*", local_only)
        page.on("pageerror", lambda err: failures.append(err.message))
        page.on(
            "requestfailed",
            lambda req: failures.append(f"{req.method} {urlsplit(req.url).path}: {req.failure}"),
        )
        page.on("console", lambda msg: failures.append(msg.text) if msg.type == "error" else None)
        page.on(
            "response", lambda res: failures.append(str(res.status)) if res.status >= 400 else None
        )
        page.goto(app.url)

        def content_read(req: Request) -> bool:
            return req.url == f"{app.url}/api/content-controls" and req.method == "GET"

        page.get_by_role("button", name="Account menu").click()
        with page.expect_request_finished(content_read):
            page.get_by_role("button", name="Settings", exact=True).click()
        interval = page.get_by_label("Collection interval")
        expect(interval).to_have_value("12")
        interval.select_option("24")
        with page.expect_request_finished(content_read):
            page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        page.reload()
        expect(interval).to_have_value("24")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        expect(page.get_by_text("No collection periods yet.")).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"empty-{width}.png", full_page=True)
        assert not services.snapshots.names()
        page.get_by_label("Backfill date").fill(yesterday.isoformat())
        page.get_by_role("button", name="Collect or resume").click()
        expect(page.locator("#archive-status")).to_have_text("0 metadata records · Collecting")
        page.screenshot(path=ARTIFACTS / f"collecting-{width}.png")
        page.get_by_role("button", name="Pause collection").click()
        expect(page.get_by_text("Paused 10 feed checkpoints.")).to_be_visible()
        assert services.archive.overview()["records"] == 0
        pause_source.set()
        page.get_by_role("button", name="Collect or resume").click()
        expect(page.get_by_text("Complete · 10/10 feeds", exact=False)).to_be_visible(
            timeout=15_000
        )
        expect(page.get_by_text("5 metadata records", exact=False)).to_be_visible()
        page.get_by_role("button", name="Create backup").click()
        expect(page.get_by_text("Local backup saved.")).to_be_visible()
        saved = page.get_by_label("Saved backup")
        expect(saved.locator("option")).to_have_count(2)
        saved.select_option(index=1)
        page.get_by_role("button", name="Restore backup").click()
        expect(page.get_by_text("Select a backup and confirm", exact=False)).to_be_visible()
        page.get_by_role("checkbox", name="Replace the current archive", exact=False).check()
        page.get_by_role("button", name="Restore backup").click()
        expect(page.get_by_text("Archive restored.")).to_be_visible()
        page.get_by_label("Before date").fill((yesterday + timedelta(days=1)).isoformat())
        with page.expect_request_finished(
            lambda req: req.url == f"{app.url}/api/data" and req.method == "GET"
        ):
            page.get_by_role("button", name="Preview retention").click()
        expect(page.get_by_text("5 matching records. Nothing was deleted.")).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"managed-{width}.png", full_page=True)
        page.reload()
        expect(page.get_by_text("5 metadata records", exact=False)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not failures, failures
        browser.close()
    assert len(services.snapshots.names()) == 1
    assert services.settings.read().core.collection_hours == 24
