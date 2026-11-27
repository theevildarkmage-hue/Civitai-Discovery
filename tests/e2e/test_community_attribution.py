from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
import pytest
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright


class AttributionMedia(Metadata):
    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        base = super().lookup(artwork, owner, allowed, deadline, tags=tags)
        if base is not None and artwork == 2:
            return replace(base, creator=101, username="Creator 1")
        return base


@pytest.mark.parametrize(
    ("width", "height", "theme"),
    [(1440, 900, "dark"), (768, 1024, "light")],
)
def test_community_artwork_credit_switches_safely_and_removed_rows_are_not_reused(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    feed = Feed()
    attack = '<img src=x onerror="window.creditInjected=true">'
    feed.rows[None] = (
        [
            {**row(1), "recommender": "FixtureFirst"},
            {**row(2), "creatorId": 101, "recommender": attack},
        ],
        None,
    )
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    service = Community(feed, AttributionMedia())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            community=service,
        )

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    shots = Path("artifacts/foundation/community-review/attribution")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(upstream)),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        context = browser.new_context(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        context.route(
            "https://civitai.com/user/**",
            lambda route: route.fulfill(content_type="text/plain", body="Synthetic profile"),
        )
        page = context.new_page()
        faults: list[str] = []
        page.on("pageerror", lambda error: faults.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        card = page.locator(".community-cards .artist-card")
        expect(card).to_have_count(1)
        attribution = card.locator(".artist-attribution")
        first = attribution.get_by_role("link", name="FixtureFirst")
        expect(first).to_have_attribute("href", "https://civitai.com/user/FixtureFirst")
        assert first.evaluate("link => link.closest('button') === null")
        assert set((first.get_attribute("rel") or "").split()) == {"noopener", "noreferrer"}
        with page.expect_popup() as opened:
            first.click()
        opened.value.wait_for_load_state()
        assert opened.value.url == "https://civitai.com/user/FixtureFirst"
        opened.value.close()
        card.get_by_role("button", name="Browse older artwork").click()
        other = attribution.get_by_role("link", name=attack)
        safe = "https://civitai.com/user/" + quote(attack, safe="~()*!.'-")
        expect(other).to_have_attribute("href", safe)
        expect(attribution.locator("img")).to_have_count(0)
        assert page.evaluate("window.creditInjected !== true")
        assert attribution.evaluate("box => box.scrollWidth <= box.clientWidth + 1")
        page.screenshot(path=shots / f"credit-{width}.png")
        card.get_by_role("button", name="Open artwork by Creator 1").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("link", name=attack)).to_have_attribute("href", safe)
        dialog.get_by_role("button", name="Close").click()
        feed.rows[None] = ([{**row(1), "recommender": "FixtureFirst"}], None)
        page.get_by_role("button", name="Refresh recommendations").click()
        expect(first).to_be_visible()
        expect(other).to_have_count(0)
        expect(card.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href",
            "https://civitai.com/images/1",
        )
        assert not faults, faults
        browser.close()
