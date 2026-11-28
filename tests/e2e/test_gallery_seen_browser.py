import hashlib
import io
import re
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


def test_tablet_seen_toolbar_keeps_labels_and_external_link_targets_usable(tmp_path: Path) -> None:
    archive = gallery_fixture(tmp_path)
    manifest = tmp_path / "modules" / "daily-gallery" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())
    seen = SeenStore(tmp_path / "views.sqlite")

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            seen=seen,
        )

    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 768, "height": 1024},
            has_touch=True,
            extra_http_headers=app.headers,
            color_scheme="light",
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        time = page.get_by_label("Chicago time")
        viewed = page.get_by_label("Previously viewed artwork")
        expect(viewed).to_be_visible()
        for select in (time, viewed):
            assert select.evaluate(
                """el => {
                    const css = getComputedStyle(el);
                    const context = document.createElement('canvas').getContext('2d');
                    context.font = css.font;
                    const needed = context.measureText(el.selectedOptions[0].label).width +
                        parseFloat(css.paddingLeft) + parseFloat(css.paddingRight) + 12;
                    return el.getBoundingClientRect().width >= needed;
                }"""
            )
        target = page.get_by_role("link", name="Open on Civitai", exact=False).first
        expect(target).to_be_visible()
        assert target.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                const x = r.left + r.width / 2, y = r.top + r.height / 2;
                return [-11, 11].every(offset => document.elementFromPoint(x, y + offset) === el);
            }"""
        )
        account = page.get_by_role("button", name="Account menu")
        account.focus()
        page.keyboard.press("Enter")
        expect(account).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Escape")
        expect(account).to_have_attribute("aria-expanded", "false")
        expect(account).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        output = Path("artifacts/foundation/gallery-seen")
        output.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=output / "tablet-toolbar.png")
        browser.close()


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
    active_owner = [OWNER]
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
            fixture_owner=lambda: active_owner[0],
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
        reading_scope = page.request.get(f"{app.url}/api/bootstrap").json()["readingScope"]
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
        expect(card).to_be_visible()
        scope = {"app_id": "daily-gallery", "day": DAY.isoformat(), "segment": "all"}
        first_page = api.get(
            "/api/app-gallery",
            params={**scope, "preserve_order": "true"},
            headers=app.headers,
        ).json()
        continuation = {**scope, "offset": "12", "page_order": first_page["pageOrder"]}
        expected_tail = api.get(
            "/api/app-gallery", params=continuation, headers=app.headers
        ).json()["cards"]
        card.scroll_into_view_if_needed()
        page.wait_for_timeout(720)  # The dwell threshold is part of the user workflow.
        assert store.names(OWNER, DAY) == frozenset()
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        expect(card).not_to_be_in_viewport()
        assert store.names(OWNER, DAY) == frozenset()

        page.evaluate("window.scrollTo({top: 1100, behavior: 'instant'})")
        page.wait_for_timeout(720)
        page.mouse.move(200, 380)
        page.mouse.wheel(0, -1800)
        page.wait_for_function("() => scrollY === 0")
        assert store.names(OWNER, DAY) == frozenset()

        card.scroll_into_view_if_needed()
        page.wait_for_timeout(720)
        page.mouse.move(200, 380)
        page.mouse.wheel(0, 1400)
        expect(
            page.get_by_role("button", name="Open artwork by NewestTie, seen", exact=True)
        ).to_have_count(1)
        assert "newesttie" in store.names(OWNER, DAY)
        retained = api.get("/api/app-gallery", params=continuation, headers=app.headers).json()[
            "cards"
        ]
        assert [work["id"] for work in retained] == [work["id"] for work in expected_tail]
        fresh = api.get(
            "/api/app-gallery", params={**scope, "preserve_order": "true"}, headers=app.headers
        ).json()
        assert fresh["cards"][0]["id"] != 4
        assert fresh["pageOrder"] != first_page["pageOrder"]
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

        def reveal_seen() -> None:
            # A fresh order puts encountered creators after unseen creators. Validate
            # both the demotion and the persisted accessible label.
            expect(page.locator(".gallery-card").first).to_be_visible()
            if not seen.count():
                page.get_by_role("button", name="Load more artists").click()
            expect(seen).to_be_visible()

        expect(page.locator(".gallery-card").first).not_to_have_accessible_name(
            "Open artwork by NewestTie, seen"
        )
        reveal_seen()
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
        reveal_seen()
        page.wait_for_function("saved => Math.abs(window.scrollY - saved) < 2", arg=position)
        assert store.artwork(OWNER, [1, 2, 3, 4, 5]) == before_restore
        page.screenshot(path=screenshots / "restored-768.png")
        page.get_by_label("Archive date").fill(previous_day.day)
        page.evaluate("window.scrollTo({top: 760, behavior: 'instant'})")
        assert page.evaluate("window.scrollY") > 600
        page.get_by_role("button", name="Show artists").evaluate("(form) => form.click()")
        expect(page.get_by_role("button", name="Open artwork by Previous Day")).to_be_visible()
        page.wait_for_function("() => window.scrollY === 0")
        page.screenshot(path=screenshots / "date-reset-768.png")
        page.get_by_label("Archive date").fill(DAY.isoformat())
        page.get_by_role("button", name="Show artists").click()
        reveal_seen()
        page.evaluate("window.scrollTo({top: 760, behavior: 'instant'})")
        nav.get_by_role("button", name="App Manager").click()
        expect(page.get_by_role("button", name="Open Daily Gallery")).to_be_visible()
        with archive.write() as db:
            # SingleHit may already lead the unseen partition. Move an unseen
            # creator that was previously below it to force a real order change.
            db.execute("UPDATE metadata SET reactions=9999 WHERE id=22")
        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(page.locator(".gallery-card").first).to_have_accessible_name(
            "Open artwork by Extra 22"
        )
        page.wait_for_function("() => window.scrollY === 0")

        # Seed a previously read trailing cohort so an existing creator can still
        # leave through the top after unseen-first partitioning moves them down.
        padding = [(600 + index, f"Later read {index}") for index in range(12)]
        with archive.write() as db:
            db.executemany(
                UPSERT,
                [
                    Artwork(
                        ident,
                        Window.on(DAY, "morning").start_ms + ident,
                        name,
                        media_type="image",
                        rating=1,
                        availability="available",
                    ).columns("synthetic", 1)
                    for ident, name in padding
                ],
            )
        store.record(OWNER, padding, DAY)
        page.get_by_role("button", name="Show artists").click()
        reveal_seen()
        total = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by DailyTotal")
        )
        if not total.count():
            page.get_by_role("button", name="Load more artists").click()
        total.get_by_role("button", name="Browse older artwork").click()
        expect(total.get_by_text("2 of 2 · image")).to_be_visible()
        if "dailytotal" in store.names(OWNER, DAY):
            expect(total).to_have_class(re.compile(r"\bis-seen-creator\b"))
            expect(total.locator(".artist-preview")).to_have_css("opacity", "0.45")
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
        saved_request = persisted.value.post_data_json
        assert isinstance(saved_request, dict) and saved_request["reading_scope"] == reading_scope
        expect(nav.get_by_role("button", name="Daily Gallery", exact=True)).to_have_attribute(
            "aria-current", "page"
        )
        assert store.artwork(OWNER, [1]) == {1}
        active_owner[0] += 1
        rejected = api.put(
            "/api/app-gallery-seen",
            params={"app_id": "daily-gallery", "day": DAY.isoformat()},
            headers={**app.headers, "Origin": app.url},
            json={"artworks": [1], "reading_scope": reading_scope},
        )
        assert rejected.status_code == 404
        assert not store.artwork(OWNER + 1, [1])
        active_owner[0] = OWNER
        assert not errors
        browser.close()
