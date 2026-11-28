import json
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from conftest import serve
from discovery_core.archive import Artwork
from discovery_core.civitai_gateway import ListingGateway
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.time_machine import HistoryCursor, TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials


def test_only_a_genuine_walk_pass_advances_the_exposed_creator(tmp_path: Path) -> None:
    creators = frozenset(range(451, 463))
    store = TimeMachine(tmp_path / "history.sqlite")
    viewed = SeenStore(tmp_path / "views.sqlite")
    photo = "https://image.civitai.com/fixture/history-scroll.png"
    for creator in sorted(creators):
        name = f"Studio_{creator - 450:02}"
        items = tuple(
            Artwork(
                creator * 10 + rank,
                1_750_000_000_000 + rank * 10_000,
                name,
                creator_id=creator,
                media_type="image",
                rating=1,
                thumbnail=photo,
                availability="available",
            )
            for rank in range(1, 3)
        )
        store.put(HistoryCursor(OWNER, creator, name, None, False, 0), items, None)

    def no_provider(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Walking saved metadata made an unexpected provider API request.")

    def cover(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == photo and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    upstream = httpx.MockTransport(no_provider)
    social = SocialGateway(credentials, upstream)
    snapshot_path = tmp_path / "social.json"
    snapshot_path.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="f" * 32,
            completed=int(time.time()),
            followed=creators,
            reacted=frozenset(),
            names=frozenset(),
            works=0,
        ).model_dump_json(),
        encoding="utf-8",
    )
    signals = SocialSnapshots(snapshot_path, social)
    history = TimeMachineJobs(store, social, ListingGateway(credentials, engine=upstream))

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=signals,
            time_machine=history,
            seen=viewed,
        )

    manifest = tmp_path / "modules" / "time-machine" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/time-machine/app.json").read_bytes())
    shots = Path("artifacts/foundation/time-machine-preparation")
    shots.mkdir(parents=True, exist_ok=True)

    def positions() -> list[tuple[int, int]]:
        with store.connect() as db:
            return [
                tuple(row)
                for row in db.execute(
                    "SELECT creator,position FROM progress WHERE owner=? ORDER BY creator",
                    (OWNER,),
                )
            ]

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(cover)),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 390, "height": 844},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            color_scheme="light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Time Machine").click()
        page.get_by_role("button", name="Open Time Machine").click()
        card = page.get_by_role("button", name="Open oldest unseen work by Studio_01", exact=False)
        first = page.locator(".artist-card", has=card)
        # Place the first card in the observation area regardless of the space
        # used by the toolbar and native fonts on this platform.
        card.evaluate("node => node.scrollIntoView({block:'center', behavior:'instant'})")
        start, end = card.evaluate(
            """node => {
                const box = node.getBoundingClientRect();
                return [scrollY, Math.ceil(scrollY + box.bottom + 20)];
            }"""
        )
        assert end - start > 24
        expect(first.get_by_text("0 of 2 seen", exact=True)).to_be_visible()

        def dwell() -> None:
            page.evaluate("() => new Promise(resolve => setTimeout(resolve, 760))")

        dwell()
        page.evaluate("top => window.scrollTo({ top, behavior:'instant' })", end)
        dwell()
        assert positions() == [(creator, 0) for creator in sorted(creators)]
        assert viewed.artwork(OWNER, [4511, 4521]) == set()
        page.evaluate("top => window.scrollTo({ top, behavior:'instant' })", start)
        dwell()
        page.mouse.move(178, 560)
        with page.expect_response(
            lambda result: (
                "/api/app-history?" in result.url
                and result.request.method == "PUT"
                and json.loads(result.request.post_data or "{}").get("action") == "seen"
            )
        ) as accepted:
            page.mouse.wheel(0, end - start)
        assert accepted.value.json()["viewed"] == [4511]
        assert positions() == [(creator, int(creator == 451)) for creator in sorted(creators)]
        assert viewed.artwork(OWNER, [4511, 4521]) == {4511}
        expect(card).to_have_accessible_name("Open oldest unseen work by Studio_01, seen")

        page.reload()
        expect(first.get_by_text("1 of 2 seen", exact=True)).to_be_visible()
        expect(first.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href",
            "https://civitai.com/images/4512",
        )
        page.evaluate("target => target.scrollIntoView({block:'center'})", card.element_handle())
        card.locator(".artist-preview img").evaluate("(img) => img.decode()")
        page.screenshot(path=shots / "walk-resumed-390.png")
        assert not errors
        browser.close()
