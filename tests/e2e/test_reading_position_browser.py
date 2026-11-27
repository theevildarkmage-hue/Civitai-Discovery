import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import ListingGateway
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.time_machine import HistoryCursor, TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import DAY
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_reading_positions_restore_only_the_same_authorized_layout(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    window = Window.on(DAY, "morning")
    archive.queue((window,), ratings=(1, 2))
    with archive.write() as db:
        db.execute("UPDATE feeds SET status='complete'")
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    window.start_ms + ident,
                    f"Gallery Artist {ident:02d}",
                    media_type="image",
                    rating=1,
                    reactions=100 - ident,
                    availability="available",
                ).columns("fixture", 1)
                for ident in range(1, 37)
            ],
        )
    history = TimeMachine(tmp_path / "history.sqlite")
    creators = {id_: ("Cedar" if id_ == 451 else f"Creator {id_}") for id_ in range(451, 467)}
    for owner, label in ((OWNER, ""), (OWNER + 1, "Other ")):
        for creator, name in creators.items():
            history.put(
                HistoryCursor(owner, creator, label + name, None, False, 0),
                tuple(
                    Artwork(
                        ident,
                        window.start_ms + ident,
                        label + name,
                        creator,
                        media_type="image",
                        rating=1,
                        availability="available",
                    )
                    for ident in range(creator * 100, creator * 100 + (26 if creator == 451 else 1))
                ),
                None,
            )

    reads: list[str] = []

    def offline(req: httpx.Request) -> httpx.Response:
        reads.append(req.url.path)
        raise AssertionError("Reading restore must not use a provider read.")

    wire = httpx.MockTransport(offline)
    gateway = SocialGateway(credentials, wire)
    signal_path = tmp_path / "signal.json"
    signal_path.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="a" * 32,
            completed=int(time.time()),
            followed=frozenset(creators),
            reacted=frozenset(),
            names=frozenset(),
            works=0,
        ).model_dump_json(),
        encoding="utf-8",
    )
    signals = SocialSnapshots(signal_path, gateway)
    jobs = TimeMachineJobs(history, gateway, ListingGateway(credentials, engine=wire))
    seen = SeenStore(tmp_path / "seen.sqlite")
    active_owner = [OWNER]

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            social=signals,
            time_machine=jobs,
            seen=seen,
        )

    for appname in ("daily-gallery", "time-machine"):
        manifest = tmp_path / "modules" / appname / "app.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes((Path("modules") / appname / "app.json").read_bytes())

    shots = Path("artifacts/foundation/reading-position")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        signals.running(),
        jobs.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: active_owner[0],
            fixture_social=True,
            module_factory=registry,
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
        page.on("pageerror", lambda failure: errors.append(failure.message))
        page.on(
            "request",
            lambda req: (
                writes.append(req.url)
                if req.method == "PUT"
                and (
                    "/api/app-gallery-seen?" in req.url
                    or (req.post_data and '"action":"seen"' in req.post_data)
                )
                else None
            ),
        )
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        nav.get_by_role("button", name="App Manager").click()
        for title in ("Daily Gallery", "Time Machine"):
            page.get_by_role("button", name=f"Enable {title}").click()
            expect(page.get_by_role("button", name=f"Open {title}")).to_be_visible()
        page.get_by_role("button", name="Open Daily Gallery").click()
        gallery = page.locator(".daily-gallery .artist-card")
        expect(gallery).to_have_count(12)
        for count in (24, 36):
            page.get_by_role("button", name="Load more artists").click()
            expect(gallery).to_have_count(count)
        gallery.nth(23).evaluate("card => card.scrollIntoView({block:'center',behavior:'instant'})")
        gallery_y = page.evaluate("scrollY")
        assert gallery_y > 1000
        nav.get_by_role("button", name="Time Machine", exact=True).click()
        search = page.get_by_role("combobox", name="Find a followed creator")
        expect(search).to_be_visible()
        walk = page.locator(".sdk-artwork-grid .artist-card")
        expect(walk).to_have_count(12)
        # Stay within the scrollable content rather than the transient footer.
        page.evaluate(
            "window.scrollTo({top:document.scrollingElement.scrollHeight-innerHeight-100,behavior:'instant'})"
        )
        walk_y = page.evaluate("scrollY")
        assert walk_y > 200
        nav.get_by_role("button", name="App Manager").click()
        nav.get_by_role("button", name="Time Machine", exact=True).click()
        expect(walk).to_have_count(12)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=walk_y)
        page.reload()
        expect(walk).to_have_count(12)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=walk_y)
        page.screenshot(path=shots / f"walk-reopened-{width}.png")
        search.fill("ced")
        page.get_by_role("option", name="Cedar", exact=False).click()
        first = page.get_by_role("button", name="Open artwork 45100 by Cedar", exact=True)
        expect(first).to_be_visible()
        details = page.locator(".sdk-artwork-grid .artist-card")
        next_works = page.get_by_role("button", name="Next works")
        expect(details).to_have_count(12)
        for count in (24, 26):
            next_works.click()
            expect(details).to_have_count(count)
        details.nth(22).evaluate("card => card.scrollIntoView({block:'center',behavior:'instant'})")
        history_y = page.evaluate("scrollY")
        assert history_y > 1000

        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(gallery).to_have_count(36)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=gallery_y)
        page.reload()
        expect(gallery).to_have_count(36)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=gallery_y)
        page.screenshot(path=shots / f"daily-reopened-{width}.png")

        nav.get_by_role("button", name="Time Machine", exact=True).click()
        expect(details).to_have_count(26)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=history_y)
        page.reload()
        expect(details).to_have_count(26)
        page.wait_for_function("saved => Math.abs(scrollY-saved) < 2", arg=history_y)
        page.screenshot(path=shots / f"creator-reopened-{width}.png")

        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(gallery).to_have_count(36)
        nav.get_by_role("button", name="App Manager").click()
        with archive.write() as db:
            db.execute("UPDATE metadata SET reactions=9000 WHERE id=27")
        nav.get_by_role("button", name="Daily Gallery", exact=True).click()
        expect(gallery).to_have_count(12)
        expect(gallery.first.locator(".gallery-card")).to_have_accessible_name(
            "Open artwork by Gallery Artist 27"
        )
        page.wait_for_function("scrollY === 0")
        page.screenshot(path=shots / f"daily-replaced-{width}.png")

        nav.get_by_role("button", name="Time Machine", exact=True).click()
        expect(details).to_have_count(26)
        active_owner[0] = OWNER + 1
        page.reload()
        expect(page.get_by_role("button", name="Import Civitai activity")).to_be_visible()
        expect(first).to_have_count(0)
        assert not writes and not reads and not errors
        assert not seen.names(OWNER, DAY)
        cursor = history.checkpoint(OWNER, 451)
        assert cursor is not None and cursor.finished and cursor.pages == 1
        browser.close()
