import hashlib
import io
import zipfile
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import httpx
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER


def test_seen_requires_an_actual_scroll_past_and_survives_reload(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    previous_day = Window.on(DAY - timedelta(days=1), "morning")
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.executemany(
            UPSERT,
            [
                Artwork(
                    111 + number,
                    previous_day.start_ms + number,
                    "Previous Day" if number == 0 else f"Earlier Artist {number}",
                    media_type="image",
                    rating=1,
                    availability="available",
                    reactions=120 - number,
                ).columns("synthetic", 1)
                for number in range(12)
            ],
        )
    store = SeenStore(tmp_path / "seen.sqlite")
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as output:
        output.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    prebuilt = package.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            seen=store,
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
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 390, "height": 620}, extra_http_headers=app.headers
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        card = page.get_by_role("button", name="Open artwork by NewestTie", exact=True)
        card.scroll_into_view_if_needed()
        page.wait_for_timeout(720)  # The dwell threshold is part of the user workflow.
        assert store.names(OWNER, DAY) == frozenset()
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        expect(card).not_to_be_in_viewport()
        assert store.names(OWNER, DAY) == frozenset()

        card.scroll_into_view_if_needed()
        page.wait_for_timeout(720)
        page.mouse.move(200, 380)
        page.mouse.wheel(0, 1400)
        expect(
            page.get_by_role("button", name="Open artwork by NewestTie, seen", exact=True)
        ).to_have_count(1)
        assert "newesttie" in store.names(OWNER, DAY)
        marks = api.put(
            "/api/app-gallery-seen",
            params={"app_id": "daily-gallery", "day": DAY.isoformat()},
            headers={**app.headers, "Origin": app.url},
            json={"artworks": [7, 8, 9]},
        )
        assert marks.status_code == 200 and marks.json() == {"marked": 0, "viewed": []}
        assert store.artwork(OWNER, [4, 7, 8, 9]) == {4}
        assert store.creators(OWNER, ["newesttie", "RestrictedCreator"]) == {"newesttie"}

        preference = page.get_by_label("Previously viewed artwork")
        expect(preference).to_have_value("dim")
        preference.select_option("show")
        page.reload()
        expect(nav.get_by_role("button", name="Daily Gallery", exact=True)).to_have_attribute(
            "aria-current", "page"
        )
        seen = page.get_by_role("button", name="Open artwork by NewestTie, seen", exact=True)
        expect(seen).to_be_visible()
        expect(preference).to_have_value("show")
        expect(seen.locator("xpath=ancestor::section[1]")).to_have_attribute(
            "data-viewed-preference", "show"
        )
        preference.select_option("dim")
        screenshots = Path("artifacts/p7/gallery-history")
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screenshots / "phone.png", full_page=True)
        for width, height in ((1440, 900), (768, 1024)):
            page.set_viewport_size({"width": width, "height": height})
            expect(seen).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=screenshots / f"seen-{width}.png", full_page=True)
        before_restore = store.artwork(OWNER, [1, 2, 3, 4, 5])
        page.evaluate("window.scrollTo({top: 760, behavior: 'instant'})")
        position = page.evaluate("window.scrollY")
        assert position > 600
        expect(nav).to_be_in_viewport()
        nav.get_by_role("button", name="App Manager").click()
        expect(page.get_by_role("button", name="Open Daily Gallery")).to_be_visible()
        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(seen).to_be_visible()
        page.wait_for_function("saved => Math.abs(window.scrollY - saved) < 2", arg=position)
        assert store.artwork(OWNER, [1, 2, 3, 4, 5]) == before_restore
        page.screenshot(path=screenshots / "restored-768.png")
        page.get_by_label("Archive date").fill(previous_day.day)
        page.evaluate("window.scrollTo({top: 760, behavior: 'instant'})")
        assert page.evaluate("window.scrollY") > 600
        page.get_by_role("button", name="Show artists").evaluate("(form) => form.click()")
        expect(page.get_by_role("button", name="Open artwork by Previous Day")).to_be_visible()
        page.wait_for_function("window.scrollY === 0")
        page.screenshot(path=screenshots / "date-reset-768.png")
        page.get_by_label("Archive date").fill(DAY.isoformat())
        page.get_by_role("button", name="Show artists").click()
        expect(seen).to_be_visible()
        page.evaluate("window.scrollTo({top: 760, behavior: 'instant'})")
        nav.get_by_role("button", name="App Manager").click()
        expect(page.get_by_role("button", name="Open Daily Gallery")).to_be_visible()
        with archive.write() as db:
            db.execute("UPDATE metadata SET reactions=9999 WHERE id=3")
        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(page.locator(".gallery-card").first).to_have_accessible_name(
            "Open artwork by SingleHit"
        )
        page.wait_for_function("window.scrollY === 0")
        total = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by DailyTotal")
        )
        total.get_by_role("button", name="Browse older artwork").click()
        expect(total.get_by_text("2 of 2 · image")).to_be_visible()
        total.scroll_into_view_if_needed()
        page.wait_for_timeout(720)
        assert not store.artwork(OWNER, [1])
        # Hold the normal debounce so a real reload is the only way this pending batch can leave.
        page.evaluate("""() => {
          const schedule = window.setTimeout.bind(window);
          window.setTimeout = (handler, delay, ...args) => {
            if (delay !== 200) return schedule(handler, delay, ...args);
            window.seenBatchPending = true;
            return schedule(handler, 10000, ...args);
          };
        }""")
        page.mouse.move(200, 420)
        page.mouse.wheel(0, 1400)
        page.wait_for_function("() => window.seenBatchPending === true")
        assert not store.artwork(OWNER, [1])
        with page.expect_request(
            lambda request: (
                "/api/app-gallery-seen?" in request.url
                and 1 in (request.post_data_json or {}).get("artworks", [])
            )
        ) as persisted:
            page.reload()
        assert persisted.value.method == "PUT"
        expect(nav.get_by_role("button", name="Daily Gallery", exact=True)).to_have_attribute(
            "aria-current", "page"
        )
        assert store.artwork(OWNER, [1]) == {1}
        assert not errors
        browser.close()
