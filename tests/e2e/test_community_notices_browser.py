from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import Literal

import httpx
import pytest
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.community import PAGE, Community
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import Route, expect, sync_playwright


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_only_new_visible_items_get_a_notice_without_replacing_the_deck(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    backend = Feed()
    backend.rows[None] = ([row(i) for i in range(1, 9)], None)
    service = Community(backend, Metadata())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], community=service
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    shots = Path("artifacts/foundation/community-notices/captures")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
        ) as app,
        httpx.Client(base_url=app.url, timeout=5.0, trust_env=False) as outsider,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(error.message))
        page.clock.install()
        page.goto(app.url)
        endpoint = "/api/app-community?app_id=community"
        assert outsider.get(f"{endpoint}&notice=image").status_code == 401
        assert page.request.get(f"{app.url}{endpoint}&notice=image").status == 404
        assert not backend.calls
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        deck = page.locator(".community-cards .artist-card")
        expect(deck).to_have_count(8)
        assert page.request.get(f"{app.url}{endpoint}&notice=image&cursor=100").status == 422
        assert (
            page.request.put(
                f"{app.url}{endpoint}&notice=image", headers={"Origin": app.url}, data={}
            ).status
            == 422
        )
        page.get_by_label("Media on this page").select_option("image")
        page.evaluate("scrollTo({top: 500, behavior:'instant'})")
        page.evaluate(
            "window._acceptanceCards = [...document.querySelectorAll('.community-cards .artist-card')]"
        )
        offset = page.evaluate("scrollY")
        assert offset > 0
        box = page.locator(".community-notice")
        backend.rows[None] = ([row(10, 26), row(11, 26), *[row(i) for i in range(1, 7)]], None)
        with page.expect_response(lambda response: "&notice=image" in response.url) as hidden:
            page.clock.fast_forward(60_500)
        assert hidden.value.json() == {
            "state": "ready",
            "count": 0,
            "capped": False,
            "restored": False,
        }
        expect(box).to_be_hidden()
        backend.rows[None] = (
            [row(9, 26), row(10, 26), row(11, 26), *[row(i) for i in range(1, 6)]],
            None,
        )
        with page.expect_response(lambda response: "&notice=image" in response.url) as visible:
            page.clock.fast_forward(60_500)
        assert visible.value.json() == {
            "state": "ready",
            "count": 1,
            "capped": False,
            "restored": False,
        }
        expect(box.get_by_text("1 new recommendation", exact=True)).to_be_visible()
        assert page.evaluate("scrollY") == offset
        assert deck.evaluate_all(
            "nodes=>nodes.length===window._acceptanceCards.length&&nodes.every((el,i)=>el===window._acceptanceCards[i])"
        )
        page.screenshot(path=shots / f"notice-{width}.png")
        backend.stale = True
        with page.expect_response(lambda response: "&notice=image" in response.url) as failed:
            page.clock.fast_forward(60_500)
        assert failed.value.json() == {"state": "unavailable"}
        expect(box.get_by_text("1 new recommendation", exact=True)).to_be_visible()
        assert page.evaluate("scrollY") == offset
        backend.stale = False
        backend.rows[None] = ([row(i) for i in range(1, 8)] + [row(12, 24)], None)
        with page.expect_response(lambda response: "&notice=image" in response.url) as restored:
            page.clock.fast_forward(60_500)
        assert restored.value.json() == {
            "state": "ready",
            "count": 1,
            "capped": False,
            "restored": True,
        }
        expect(box.get_by_text("1 recommendation available", exact=True)).to_be_visible()
        backend.rows[None] = (
            [row(9, 26), row(10, 26), row(11, 26), *[row(i) for i in range(1, 6)]],
            None,
        )
        route = "**/api/app-community?app_id=community&notice=image"
        held: list[Route] = []
        page.route(route, lambda request: held.append(request))
        page.clock.fast_forward(60_500)
        deadline = monotonic() + 3
        while not held and monotonic() < deadline:
            page.wait_for_timeout(25)
        assert len(held) == 1
        with page.expect_event(
            "requestfailed", predicate=lambda request: "&notice=image" in request.url
        ) as retired:
            box.get_by_role("button", name="Refresh to show").click()
        assert retired.value.failure == "net::ERR_ABORTED"
        held.pop().fulfill(json={"state": "ready", "count": 21, "capped": False, "restored": False})
        page.unroute(route)
        expect(
            page.get_by_role("button", name="Open artwork by Creator 9", exact=True)
        ).to_be_visible()
        # A progressive refresh paints its first cards before scheduling notices.
        expect(deck).to_have_count(6)
        expect(box).to_be_hidden()
        assert page.evaluate("scrollY") == 0
        backend.rows = {
            cursor: ([row(1000 + PAGE * n + j, 27) for j in range(PAGE)], str(500 - n))
            for n, cursor in enumerate((None, "500", "499", "498"))
        }
        count = len(backend.calls)
        with page.expect_response(lambda response: "&notice=image" in response.url) as capped:
            page.clock.fast_forward(60_500)
        assert capped.value.json() == {
            "state": "ready",
            "count": 32,
            "capped": True,
            "restored": False,
        }
        expect(box.get_by_text("32+ new recommendations", exact=True)).to_be_visible()
        assert len(backend.calls) == count + 4
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        count = len(backend.calls)
        page.clock.fast_forward(120_500)
        assert len(backend.calls) == count
        page.get_by_role("navigation").get_by_role("button", name="Community", exact=True).click()
        # Re-entry preserves the last authorized page and its filter. The new
        # feed cannot appear until the owner asks for a foreground refresh.
        expect(deck).to_have_count(6)
        expect(page.get_by_label("Media on this page")).to_have_value("image")
        expect(page.get_by_role("button", name="Open artwork by Creator 9")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Creator 1000")).to_have_count(0)
        assert len(backend.calls) == count
        page.get_by_role("button", name="Refresh recommendations").click()
        expect(deck).to_have_count(8)
        expect(page.get_by_role("button", name="Open artwork by Creator 1000")).to_be_visible()
        page.context.set_extra_http_headers({})
        count = len(backend.calls)
        with page.expect_response(lambda response: "&notice=image" in response.url) as revoked:
            page.clock.fast_forward(60_500)
        assert revoked.value.status == 401
        expect(page.get_by_text("Community needs a fresh sign-in.", exact=False)).to_be_visible()
        expect(deck).to_have_count(0)
        assert len(backend.calls) == count and not problems
        browser.close()
