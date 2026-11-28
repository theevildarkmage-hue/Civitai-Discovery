import hashlib
import io
import threading
import zipfile
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import Page
from discovery_core.data_http import DataServices
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.state import CaptureUpdate, SettingsStore
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_gallery_build_stop_resume_and_safe_rebuild(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    stamp = datetime(2026, 2, 4, tzinfo=UTC)
    day = date(2026, 2, 1)
    morning, evening = [Window.on(day, segment) for segment in ("morning", "evening")]
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate.model_validate(
            {
                "revision": settings.read().revision,
                "values": {"enabled": False, "hours": 12, "coverage": "safe", "minute": None},
            }
        )
    )
    active_owner = OWNER
    calls: list[tuple[str, int, str | None]] = []
    mode = "hold"
    delayed, release = threading.Event(), threading.Event()
    staged, merge = threading.Event(), threading.Event()

    def listing(window: Window, rating: int, ident: int, creator: str) -> Page:
        return Page(
            (
                Artwork(
                    ident,
                    window.start_ms + 45,
                    creator,
                    media_type="image",
                    rating=rating,
                    availability="available",
                ),
                Artwork(9000 + ident, window.start_ms - 1, rating=rating),
            ),
            None,
        )

    def fetch(rating: int, cursor: str | None, cancel: threading.Event) -> Page:
        action = mode
        calls.append((action, rating, cursor))
        if action == "hold":
            assert (rating, cursor) == (1, "earlier-listing")
            delayed.set()
            assert release.wait(10) and cancel.is_set()
            return listing(evening, rating, 66, "Canceled Creator")
        if action == "continue":
            assert cursor == ("earlier-listing" if rating == 1 else None)
            return listing(evening, rating, 99 + rating, "Evening Builder")
        if action == "rebuild":
            assert cursor is None
            if rating == 2:
                staged.set()
                assert merge.wait(10)
            return listing(morning, rating, 120 + rating, "Rebuilt Creator")
        assert action == "unreachable"
        return Page((), None)

    data = DataServices(
        tmp_path, settings, lambda: (active_owner, "fixture-credential"), fetch, clock=lambda: stamp
    )
    archive = data.archive
    archive.queue((morning, evening), ratings=(1, 2))
    for rating in (1, 2):
        feed = archive.due(10, ratings=(rating,), windows=(morning,))
        assert feed is not None
        artwork = listing(morning, rating, 10 + rating, "Saved Morning")
        archive.commit_page(
            feed, artwork.rows, artwork.cursor, observed_at=10, ordered=True, covered=True
        )
    feed = archive.due(10, ratings=(1,), windows=(evening,))
    assert feed is not None
    archive.commit_page(
        feed,
        (
            Artwork(
                35,
                evening.start_ms + 50,
                "Saved Evening",
                media_type="image",
                rating=1,
                availability="available",
            ),
        ),
        "earlier-listing",
        observed_at=10,
        ordered=True,
        covered=True,
    )
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: active_owner,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            data=data,
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as pw,
    ):
        endpoint = "/api/app-gallery-build"
        params = {
            "app_id": "daily-gallery",
            "day": day.isoformat(),
            "segment": "all",
            "coverage": "safe",
        }
        assert api.get(endpoint, params=params).status_code == 401
        assert api.get(endpoint, params=params, headers=app.headers).status_code == 404
        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            extra_http_headers=app.headers,
            color_scheme=theme,
            viewport={"width": width, "height": height},
            has_touch=width == 768,
        )
        errors: list[str] = []
        commands: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response",
            lambda result: errors.append(f"HTTP {result.status}") if result.status >= 400 else None,
        )
        page.on(
            "requestfailed",
            lambda req: (
                errors.append(f"{req.method} {httpx.URL(req.url).path}: {req.failure or 'failed'}")
                if req.failure != "net::ERR_ABORTED" or endpoint not in req.url
                else None
            ),
        )
        page.on(
            "request",
            lambda req: (
                commands.append(req.post_data or "")
                if req.method == "PUT" and endpoint in req.url
                else None
            ),
        )
        page.goto(app.url)
        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Collect or rebuild selected archive periods when you choose")
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        old_card = page.get_by_role("button", name="Open artwork by Saved Morning", exact=True)
        expect(old_card).to_be_visible()
        shell = page.get_by_role("region", name="Build gallery archive")
        expect(shell).to_be_hidden()
        assert calls == []
        assert (
            api.get(
                endpoint, params={**params, "app_id": "time-machine"}, headers=app.headers
            ).status_code
            == 404
        )
        assert (
            api.put(
                endpoint,
                params=params,
                json={"action": "start"},
                headers={**app.headers, "Origin": "https://elsewhere.invalid"},
            ).status_code
            == 403
        )
        assert (
            api.get(
                endpoint, params={**params, "day": "2026-02-04"}, headers=app.headers
            ).status_code
            == 422
        )

        def requested_full_day() -> None:
            page.get_by_label("Archive date").fill(day.isoformat())
            page.get_by_label("Chicago time").select_option("all")
            page.get_by_role("button", name="Show artists").click()
            expect(shell).to_be_visible()

        requested_full_day()
        expect(shell.get_by_text("2 of 4 feeds complete", exact=False)).to_be_visible()
        expect(shell.get_by_text("Planning estimate", exact=False)).to_be_visible()
        assert not calls and not commands
        shell.get_by_label("Build coverage").select_option("mature")
        expect(shell.get_by_text("2 of 6 feeds complete", exact=False)).to_be_visible()
        shell.get_by_label("Build coverage").select_option("safe")
        expect(shell.get_by_text("2 of 4 feeds complete", exact=False)).to_be_visible()
        shots = Path("artifacts/foundation/gallery-build")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"setup-{theme}-{width}.png")
        shell.get_by_role("button", name="Build gallery", exact=True).click()
        try:
            assert delayed.wait(5)
            expect(shell.get_by_role("progressbar")).to_be_visible()
            assert api.get(endpoint, params=params, headers=app.headers).json()["records"] == 3
            shell.get_by_role("button", name="Stop build").click()
            expect(shell.get_by_text("Build stopped", exact=False)).to_be_visible()
            expect(shell.get_by_role("button", name="Continue building")).to_be_visible()
        finally:
            release.set()
        page.screenshot(path=shots / f"paused-{theme}-{width}.png")
        assert len(calls) == 1 and calls[0][2] == "earlier-listing"
        with archive.connection() as db:
            assert db.execute("SELECT id FROM metadata WHERE id=66").fetchone() is None
        page.reload()
        expect(old_card).to_be_visible()
        old_card.evaluate("node => { window.previousBuildCard = node; }")
        requested_full_day()
        page.wait_for_function("() => !window.previousBuildCard.isConnected")
        expect(old_card).to_be_visible()
        resume = shell.get_by_role("button", name="Continue building")
        expect(resume).to_be_enabled()
        build_route = f"**{endpoint}?*"
        status_reads: list[Route] = []

        def hold_status(route: Route) -> None:
            if route.request.method == "GET":
                status_reads.append(route)
            else:
                route.continue_()

        # A repeated read of the same gallery must not replace an actionable
        # checkpoint with a new loading state just before the user clicks it.
        page.route(build_route, hold_status)
        try:
            old_card.evaluate("node => { window.previousBuildCard = node; }")
            requested_full_day()
            page.wait_for_function("() => !window.previousBuildCard.isConnected")
            expect(old_card).to_be_visible()
            expect(resume).to_be_enabled()
            assert not status_reads
        finally:
            for route in status_reads:
                route.continue_()
            page.unroute(build_route, hold_status)

        mode = "continue"
        held: list[Route] = []

        def hold_continue(route: Route) -> None:
            if route.request.method == "PUT" and route.request.post_data_json == {
                "action": "continue"
            }:
                held.append(route)
            else:
                route.continue_()

        page.route(build_route, hold_continue)
        with page.expect_request(lambda req: endpoint in req.url and req.method == "PUT"):
            resume.click()
        # The same gallery can reload before the explicit command answers.
        # Wait for its real repaint, not just its response headers.
        old_card.evaluate("node => { window.previousBuildCard = node; }")
        requested_full_day()
        page.wait_for_function("() => !window.previousBuildCard.isConnected")
        expect(old_card).to_be_visible()
        expect(resume).to_be_disabled()
        assert len(held) == 1
        held.pop().continue_()
        page.unroute(build_route, hold_continue)
        expect(page.get_by_text("Archive coverage complete", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Evening Builder")).to_be_visible()
        assert calls[1:] == [("continue", 1, "earlier-listing"), ("continue", 2, None)]

        def rebuild_menu() -> None:
            with page.expect_request_finished(
                lambda req: "/api/app-gallery-calendar?" in req.url and req.method == "GET"
            ):
                page.get_by_role("button", name="Browse archive calendar").click()
            page.get_by_role("button", name="Build or rebuild").click()
            expect(shell).to_be_visible()
            shell.get_by_label("Build period (Chicago)").select_option("morning")
            shell.get_by_role("button", name="Rebuild selected").click()
            expect(page.get_by_role("dialog", name="Rebuild saved gallery?")).to_be_visible()

        before = len(commands)
        rebuild_menu()
        dialog = page.get_by_role("dialog", name="Rebuild saved gallery?")
        expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
        expect(
            dialog.get_by_text("February 1, 2026 · Morning · PG + PG-13.", exact=False)
        ).to_be_visible()
        page.screenshot(path=shots / f"confirm-{theme}-{width}.png")
        dialog.get_by_role("button", name="Cancel").click()
        assert len(commands) == before
        shell.get_by_role("button", name="Rebuild selected").click()
        mode = "rebuild"
        dialog.get_by_role("button", name="Confirm rebuild").click()
        try:
            assert staged.wait(6)
            expect(
                shell.get_by_text("The saved gallery stays available", exact=False)
            ).to_be_visible()
            expect(shell.get_by_text("1 of 2 feeds complete", exact=False)).to_be_visible()
            expect(old_card).to_be_visible()
            expect(
                page.get_by_role("button", name="Open artwork by Rebuilt Creator")
            ).to_have_count(0)
            assert len(commands) == before + 1
            page.screenshot(path=shots / f"rebuilding-{theme}-{width}.png")
        finally:
            merge.set()
        expect(page.get_by_role("button", name="Open artwork by Rebuilt Creator")).to_be_visible()
        expect(old_card).to_be_visible()
        assert len(calls) == 5

        mode = "unreachable"
        rebuild_menu()
        dialog.get_by_role("button", name="Confirm rebuild").click()
        expect(
            shell.get_by_text("The provider did not prove complete coverage", exact=False)
        ).to_be_visible()
        expect(shell.get_by_role("button", name="Continue rebuild")).to_be_visible()
        expect(old_card).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Rebuilt Creator")).to_be_visible()
        page.screenshot(path=shots / f"unreachable-{theme}-{width}.png")
        assert not errors
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        browser.close()
