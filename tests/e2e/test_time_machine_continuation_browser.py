import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.archive import Artwork
from discovery_core.civitai_gateway import ENDPOINT, ListingGateway
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.time_machine import HistoryCursor, TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_running_out_of_creator_history_refills_only_after_a_real_scroll(
    tmp_path: Path, width: int, height: int
) -> None:
    follows = [451, 452]
    clock = [time.time()]
    store = TimeMachine(tmp_path / "history.sqlite")
    photo = "https://image.civitai.com/fixture/history-continuation.png"

    def work(ident: int, actor: int, name: str) -> Artwork:
        return Artwork(
            ident,
            1_750_000_000_000 + ident * 1000,
            name,
            creator_id=actor,
            media_type="image",
            rating=16 if ident == 114 else 1,
            thumbnail=photo,
            availability="available",
        )

    store.put(
        HistoryCursor(OWNER, 451, "Cedar", None, False, 0),
        tuple(work(ident, 451, "Cedar") for ident in range(101, 115)),
        "saved-boundary",
    )
    store.put(HistoryCursor(OWNER, 452, "Elm", None, False, 0), (work(201, 452, "Elm"),), None)
    listing: list[tuple[int, str | None]] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope(follows)
        if request.url.path.endswith("image.getInfinite"):
            return envelope({"items": [], "nextCursor": None})
        assert request.method == "GET" and str(request.url).startswith(ENDPOINT + "?")
        assert request.url.params["sort"] == "Oldest"
        hit = (int(request.url.params["userId"]), request.url.params.get("cursor"))
        listing.append(hit)
        assert hit == (451, "saved-boundary")
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": 115,
                        "userId": 451,
                        "username": "Cedar",
                        "createdAt": "2025-09-16T06:50:00Z",
                        "browsingLevel": 1,
                        "type": "image",
                        "url": photo,
                    }
                ],
                "metadata": {},
            },
        )

    def cover(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == photo and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    snapshot_path = tmp_path / "social.json"
    snapshot_path.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="e" * 32,
            completed=int(clock[0]),
            followed=frozenset(follows),
            reacted=frozenset(),
            names=frozenset(),
            works=0,
        ).model_dump_json(),
        encoding="utf-8",
    )
    wire = httpx.MockTransport(upstream)
    gateway = SocialGateway(credentials, wire)
    signals = SocialSnapshots(snapshot_path, gateway, lambda: clock[0])
    jobs = TimeMachineJobs(store, gateway, ListingGateway(credentials, engine=wire))

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=signals,
            time_machine=jobs,
        )

    manifest = tmp_path / "modules" / "time-machine" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/time-machine/app.json").read_bytes())
    shots = Path("artifacts/foundation/time-machine-continuation")
    shots.mkdir(parents=True, exist_ok=True)

    with (
        signals.running(),
        jobs.lifecycle(),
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
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            color_scheme="dark" if width == 1440 else "light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Time Machine").click()
        page.get_by_role("button", name="Open Time Machine").click()
        field = page.get_by_role("combobox", name="Find a followed creator")
        field.fill("ced")
        page.get_by_role("option", name="Cedar", exact=False).click()
        front = page.get_by_role("button", name="Open artwork 101 by Cedar")
        front.evaluate("card => card.setAttribute('data-original-work', 'yes')")
        local = page.get_by_role("button", name="Open artwork 113 by Cedar", exact=True)
        latest = page.get_by_role("button", name="Open artwork 115 by Cedar", exact=True)
        expect(local).to_have_count(0)
        expect(page.get_by_role("button", name="Next works")).to_be_visible()
        page.evaluate(
            "window.scrollTo({top: document.documentElement.scrollHeight, behavior:'instant'})"
        )
        expect(local).to_have_count(0)
        assert not listing
        page.evaluate("window.scrollTo({top: 0, behavior:'instant'})")
        page.wait_for_function("scrollY === 0")
        page.mouse.move(width // 2, height // 2)
        page.mouse.wheel(0, 3700)
        expect(local).to_be_visible()
        expect(front).to_have_attribute("data-original-work", "yes")
        assert not listing
        local.locator(".artist-preview img").evaluate("(img) => img.decode()")
        page.screenshot(path=shots / f"saved-more-{width}.png")

        page.mouse.wheel(0, 4500)
        expect(latest).to_be_visible()
        expect(front).to_have_attribute("data-original-work", "yes")
        expect(
            page.get_by_role("button", name="Open artwork 114 by Cedar", exact=True)
        ).to_have_count(0)
        expect(page.get_by_role("button", name="Load more creator work")).to_have_count(0)
        assert listing == [(451, "saved-boundary")]
        stored = store.checkpoint(OWNER, 451)
        assert stored is not None and stored.finished and stored.pages == 2
        latest.locator(".artist-preview img").evaluate("(img) => img.decode()")
        expect(page.get_by_role("button", name="Retry preview")).to_have_count(0)
        page.screenshot(path=shots / f"refilled-{width}.png")

        page.get_by_role("button", name="Back to the Time Machine walk").click()
        cedar = page.get_by_role("button", name="Open oldest unseen work by Cedar", exact=True)
        refresh = page.get_by_role("button", name="Refresh followed creators")
        expect(cedar).to_be_visible()
        follows[:] = [452]
        clock[0] += 16
        refresh.click()
        expect(cedar).to_have_count(0)
        assert (
            page.request.get(f"{app.url}/api/app-history?app_id=time-machine&creator=451").status
            == 409
        )
        follows[:] = [451, 452]
        clock[0] += 16
        refresh.click()
        expect(cedar).to_be_visible()
        assert store.checkpoint(OWNER, 451) == stored
        assert listing == [(451, "saved-boundary")]
        assert not errors
        browser.close()
