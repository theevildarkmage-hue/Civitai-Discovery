from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Literal

import httpx
import pytest
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, EdgeOperation
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright


class DelayedMetadata(Metadata):
    def __init__(self) -> None:
        self.first_ready = Event()
        self.later_entered = Event()
        self.release = Event()

    def lookup(
        self, artwork: int, owner: int, allowed: Callable[[], bool], deadline: float, *, tags: bool
    ) -> CommunityArt | None:
        if artwork == 8:
            self.later_entered.set()
            assert self.release.wait(6), "Fixture metadata was not released"
        found = super().lookup(artwork, owner, allowed, deadline, tags=tags)
        if artwork == 1:
            self.first_ready.set()
        return found


class RevalidatedFeed(Feed):
    def __init__(self) -> None:
        super().__init__()
        self.rows[None] = ([row(i) for i in range(1, 9)], None)
        self.status_calls = 0
        self.checking = Event()
        self.release = Event()

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        result = super().request(owner, operation, fields)
        if operation == "status":
            self.status_calls += 1
            if self.status_calls == 2:
                self.checking.set()
                assert self.release.wait(6), "Fixture membership check was not released"
                result["beta"] = {"available": True, "accessMode": "denied"}
        return result


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
@pytest.mark.parametrize("denied", [False, True])
def test_first_verified_artwork_does_not_wait_for_later_metadata(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"], denied: bool
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    backend = RevalidatedFeed() if denied else Feed()
    backend.rows[None] = ([row(i) for i in range(1, 9)], None)
    metadata = DelayedMetadata()
    service = Community(backend, metadata)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], community=service
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        cards = page.locator(".community-cards .artist-card")
        first = cards.filter(has_text="Creator 1")
        shots = Path("artifacts/foundation/community-progressive")
        shots.mkdir(parents=True, exist_ok=True)
        try:
            assert metadata.first_ready.wait(2)
            image = first.locator("img[data-loaded=true]")
            expect(image).to_be_visible(timeout=1800)
            image.evaluate("image => image.decode()")
            if isinstance(backend, RevalidatedFeed):
                assert backend.checking.wait(2)
                assert not metadata.later_entered.is_set()
            else:
                assert metadata.later_entered.wait(2)
            assert not metadata.release.is_set()
            expect(cards.filter(has_text="Creator 8")).to_have_count(0)
            first.get_by_role("button", name="Artwork details").click(timeout=1500)
            expect(page.get_by_role("dialog")).to_be_visible(timeout=1500)
            if not denied:
                page.screenshot(path=shots / f"details-during-later-preparation-{width}.png")
                page.keyboard.press("Escape")
            assert backend.calls == [None]
        finally:
            metadata.release.set()
            if isinstance(backend, RevalidatedFeed):
                backend.release.set()
        if denied:
            expect(
                page.get_by_text("This verified account cannot access this Community operation.")
            ).to_be_visible()
            expect(page.get_by_role("dialog")).to_have_count(0)
            expect(cards).to_have_count(0)
            assert not metadata.later_entered.is_set() and backend.calls == [None]
            page.screenshot(path=shots / f"revoked-during-preparation-{width}.png")
            browser.close()
            return
        expect(cards).to_have_count(8)
        final = cards.filter(has_text="Creator 8")
        final.scroll_into_view_if_needed()
        final.locator("img[data-loaded=true]").evaluate("image => image.decode()")
        page.screenshot(path=shots / f"prepared-after-scroll-{width}.png")
        assert backend.calls == [None]
        browser.close()
