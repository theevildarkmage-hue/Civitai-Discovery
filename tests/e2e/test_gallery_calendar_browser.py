import hashlib
import io
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import CHICAGO, UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import Locator, Route, expect, sync_playwright
from social_fixture import OWNER, credentials, provider


@pytest.mark.parametrize(
    ("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light"), (390, 620, "dark")]
)
def test_daily_calendar_and_covered_session_restart(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = gallery_fixture(tmp_path)
    partial = date(2024, 10, 28)
    earlier = date(2024, 10, 12)
    missing = date(2024, 10, 23)
    windows = [
        Window.on(day, period) for day in (earlier, partial) for period in ("morning", "evening")
    ]
    archive.queue(windows)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute(
            "UPDATE feeds SET status='complete' WHERE day=? OR (day=? AND segment='evening')",
            (earlier.isoformat(), partial.isoformat()),
        )
        db.executemany(
            UPSERT,
            [
                Artwork(
                    701,
                    windows[0].start_ms + 50,
                    "Earlier Artist",
                    media_type="image",
                    rating=1,
                    availability="available",
                    base_model="Archive Model",
                ).columns("fixture", 1),
                Artwork(
                    702,
                    windows[3].start_ms + 50,
                    "Partial Day Artist",
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("fixture", 1),
            ],
        )

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()
    outbound: list[httpx.Request] = []
    social = SocialSnapshots(
        tmp_path / "signals.json",
        SocialGateway(credentials, httpx.MockTransport(provider(outbound))),
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            social,
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as api,
        sync_playwright() as pw,
    ):
        index = "/api/app-gallery-calendar"
        params = {"app_id": "daily-gallery", "month": "2024-10"}
        assert api.get(index, params=params).status_code == 401
        assert api.get(index, params=params, headers=app.headers).status_code == 404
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
        errors: list[str] = []
        gallery_reads: list[dict[str, list[str]]] = []
        calendar_reads: list[str] = []
        http_failure: list[int] = []
        page.on("pageerror", lambda error: errors.append(error.message))

        def observe(url: str) -> None:
            address = urlsplit(url)
            query = parse_qs(address.query)
            if address.path == "/api/app-gallery":
                gallery_reads.append(query)
            elif address.path == index:
                calendar_reads.append(query["month"][0])

        page.on("request", lambda request: observe(request.url))
        page.on(
            "response",
            lambda response: (
                http_failure.append(response.status) if response.status >= 400 else None
            ),
        )
        page.on(
            "requestfailed",
            lambda request: (
                errors.append(request.failure or "unavailable")
                if index not in request.url or request.failure != "net::ERR_ABORTED"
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
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        official = page.get_by_label("Archive date")
        period = page.get_by_label("Chicago time")
        view = page.get_by_label("Gallery view")
        expect(official).to_have_value(DAY.isoformat())
        expect(view.locator("option")).to_have_text(
            ["Popular", "Followed First", "New to You", "For You", "Emerging"]
        )
        assert not calendar_reads and len(gallery_reads) == 1 and "day" not in gallery_reads[0]
        assert not outbound
        assert (
            api.get(index, params={**params, "month": "2024-13"}, headers=app.headers).status_code
            == 422
        )
        assert (
            api.get(
                index, params={**params, "app_id": "time-machine"}, headers=app.headers
            ).status_code
            == 404
        )

        trigger = page.get_by_role("button", name="Browse archive calendar")
        panel = page.get_by_role("region", name="Choose gallery date")
        if width >= 768:
            assert page.locator(".gallery-controls").evaluate("""form => {
                const controls = [form.querySelector('input[type=date]'), form.querySelector('button[title^="Browse archive calendar"]'), form.querySelector('button[type=submit]'), form.querySelector('.sdk-artwork-appearance > summary')];
                return controls.every(Boolean) && controls.every(control => Math.abs(control.getBoundingClientRect().bottom - controls[0].getBoundingClientRect().bottom) <= 1);
            }""")

        def cell(day: date) -> Locator:
            return panel.locator(f'[data-calendar-day="{day}"]')

        output = Path("artifacts/foundation/gallery-calendar")
        output.mkdir(parents=True, exist_ok=True)
        trigger.press("ArrowDown")
        expect(cell(DAY)).to_be_focused()
        expect(cell(DAY)).to_have_attribute("data-coverage", "saved")
        expect(panel.locator("[data-calendar-day]")).to_have_count(42)
        cell(DAY).press("Escape")
        expect(trigger).to_be_focused()
        expect(panel).to_be_hidden()
        trigger.click()
        expect(panel).to_have_attribute("aria-busy", "false")
        expect(panel.get_by_text("November 2024", exact=True)).to_be_visible()
        assert len(gallery_reads) == 1

        held: list[Route] = []

        def late(route: Route) -> None:
            if "month=2024-10" in route.request.url and not held:
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/app-gallery-calendar?*", late)
        back = panel.get_by_role("button", name="Previous month")
        forwards = panel.get_by_role("button", name="Next month")
        with page.expect_request(lambda request: "month=2024-10" in request.url):
            back.click()
        expect(panel.get_by_text("October 2024", exact=True)).to_be_visible()
        forwards.click()
        expect(cell(DAY)).to_have_attribute("data-coverage", "saved")
        expect(panel.get_by_text("November 2024", exact=True)).to_be_visible()
        assert len(held) == 1
        held[0].fulfill(json=api.get(index, params=params, headers=app.headers).json())
        expect(panel.get_by_text("November 2024", exact=True)).to_be_visible()
        page.unroute("**/api/app-gallery-calendar?*", late)
        back.click()
        expect(cell(partial)).to_have_attribute("data-coverage", "partial")
        expect(cell(earlier)).to_have_attribute("data-coverage", "saved")
        expect(cell(missing)).to_have_accessible_name(
            "Wednesday, October 23, 2024, No saved coverage"
        )
        assert panel.evaluate(
            "el => { const box = el.getBoundingClientRect(); return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight; }"
        )
        page.screenshot(path=output / f"month-{theme}-{width}.png", animations="disabled")

        # A failed, explicitly triggered metadata refresh retains the last known dots and selection.
        page.route(
            "**/api/app-gallery-calendar?*", lambda route: route.fulfill(status=503, json={})
        )
        with page.expect_response(lambda result: result.status == 503 and index in result.url):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(
            panel.get_by_text("Saved-day coverage could not refresh.", exact=False)
        ).to_be_visible()
        expect(cell(earlier)).to_have_attribute("data-coverage", "saved")
        assert len(gallery_reads) == 1
        page.unroute("**/api/app-gallery-calendar?*")

        cell(partial).click()
        expect(official).to_have_value(partial.isoformat())
        expect(period).to_have_value("evening")
        expect(
            page.get_by_role("button", name="Open artwork by Partial Day Artist")
        ).to_be_visible()
        trigger.click()
        panel.get_by_role("group", name="Gallery window").get_by_role(
            "button", name="Morning"
        ).click()
        expect(page.get_by_text("Archive coverage is partial", exact=False)).to_be_visible()
        expect(period).to_have_value("morning")
        trigger.click()
        cell(earlier).click()
        expect(period).to_have_value("all")
        expect(page.get_by_role("button", name="Open artwork by Earlier Artist")).to_be_visible()
        page.get_by_role("button", name="Filters", exact=True).click()
        page.get_by_label("Generation model").select_option("Archive Model")
        expect(page.get_by_role("button", name="Filters · 1")).to_be_visible()
        view.select_option("new")
        expect(page.get_by_role("button", name="Import follows and reactions")).to_be_enabled()
        assert not outbound
        before = len(gallery_reads)
        page.reload()
        expect(official).to_have_value(earlier.isoformat())
        expect(view).to_have_value("new")
        expect(page.get_by_role("button", name="Filters · 1")).to_be_visible()
        assert len(gallery_reads) == before + 1 and gallery_reads[-1]["model"] == ["Archive Model"]
        assert gallery_reads[-1]["day"] == [earlier.isoformat()]
        assert gallery_reads[-1]["view"] == ["new"]
        assert not outbound

        # Only the explicitly chosen half was invalidated. The last complete local
        # window can open without making an artwork request for the retired date.
        with archive.write() as db:
            db.execute("UPDATE feeds SET status='paused' WHERE day=?", (earlier.isoformat(),))
        before = len(gallery_reads)
        page.reload()
        expect(official).to_have_value(DAY.isoformat())
        expect(view).to_have_value("new")
        expect(page.get_by_role("button", name="Filters", exact=True)).to_be_visible()
        assert len(gallery_reads) == before + 1 and "day" not in gallery_reads[-1]
        view.select_option("popular")
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        trigger.click()
        panel.get_by_role("button", name="Most recent day").click()
        today = datetime.now(CHICAGO).date()
        expect(official).to_have_value((today - timedelta(days=1)).isoformat())
        expect(page.get_by_text("No collection coverage recorded", exact=False)).to_be_visible()
        trigger.click()
        # On the first of a month the newest selectable month is still the previous one.
        adjacent = cell(today)
        if adjacent.count():
            expect(adjacent).to_be_disabled()
        expect(panel.get_by_role("button", name="Next month")).to_be_disabled()
        panel.get_by_role("button", name="Latest saved").click()
        expect(official).to_have_value(DAY.isoformat())
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        assert not outbound and not errors
        assert http_failure == [503]
        browser.close()


@pytest.mark.parametrize(
    ("day", "utc_samples", "width", "height", "theme"),
    [
        (
            "2024-11-03",
            (
                "04:59:59.999",
                "05:00:00",
                "06:30:00",
                "07:30:00",
                "17:59:59.999",
                "18:00:00",
                "2024-11-04T05:59:59.999",
                "2024-11-04T06:00:00",
            ),
            1440,
            900,
            "dark",
        ),
        (
            "2025-03-09",
            (
                "05:59:59.999",
                "06:00:00",
                "07:59:59.999",
                "08:00:00",
                "16:59:59.999",
                "17:00:00",
                "2025-03-10T04:59:59.999",
                "2025-03-10T05:00:00",
            ),
            768,
            1024,
            "light",
        ),
    ],
)
def test_calendar_partitions_literal_chicago_transition_instants(
    tmp_path: Path,
    day: str,
    utc_samples: tuple[str, ...],
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    selected = date.fromisoformat(day)
    prior, following = selected - timedelta(days=1), selected + timedelta(days=1)
    archive.queue(
        [
            Window.on(d, part)
            for d in (prior, selected, following)
            for part in ("morning", "evening")
        ]
    )
    with archive.write() as db:
        db.execute("UPDATE feeds SET status='complete'")
        for i, value in enumerate(utc_samples, 1):
            utc = datetime.fromisoformat((value if "T" in value else day + "T" + value) + "+00:00")
            db.execute(
                UPSERT,
                Artwork(
                    i,
                    int(utc.timestamp() * 1000),
                    f"Fixture instant {i}",
                    rating=1,
                    availability="available",
                    media_type="image",
                ).columns("fixture", 1),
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
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            timezone_id="Asia/Tokyo",
            color_scheme=theme,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        output = Path("artifacts/foundation/gallery-calendar")
        output.mkdir(parents=True, exist_ok=True)
        for chosen, part, expected in (
            (prior, "all", (1,)),
            (selected, "morning", (2, 3, 4, 5)),
            (selected, "evening", (6, 7)),
            (selected, "all", (2, 3, 4, 5, 6, 7)),
            (following, "all", (8,)),
        ):
            page.get_by_label("Archive date").fill(chosen.isoformat())
            page.get_by_label("Chicago time").select_option(part)
            page.get_by_role("button", name="Show artists").click()
            expect(page.get_by_label("Archive date")).to_have_value(chosen.isoformat())
            expect(page.get_by_label("Chicago time")).to_have_value(part)
            cards = page.get_by_role("button", name="Open artwork by Fixture instant", exact=False)
            expect(cards).to_have_count(len(expected))
            for item in expected:
                expect(
                    page.get_by_role(
                        "button", name=f"Open artwork by Fixture instant {item}", exact=True
                    )
                ).to_have_count(1)
            if part == "all" and chosen == selected:
                page.screenshot(path=output / f"dst-{width}.png", animations="disabled")
        assert not errors
        browser.close()
