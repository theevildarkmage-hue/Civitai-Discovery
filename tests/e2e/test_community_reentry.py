from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from community_notice_fixture import SCOPE, Feed, Metadata, row
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, CommunityError, EdgeOperation
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright


class StatusFeed(Feed):
    mode: str = "unavailable"
    status_calls: int = 0

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        if operation == "status":
            self.status_calls += 1
            if self.mode == "unavailable":
                raise CommunityError("unavailable")
            value = super().request(owner, operation, fields)
            return value if self.mode == "online" else {**value, "member": {"id": 88}}
        return super().request(owner, operation, fields)


def test_resume_cannot_extend_or_restore_retired_authority() -> None:
    backend = StatusFeed()
    backend.mode = "online"
    broker = Community(backend, Metadata())
    original = broker.page(SCOPE, None, lambda: True)
    key = original["resumeKey"]
    assert isinstance(key, str)
    with broker.lock:
        receipt = broker.pages[SCOPE.app]

    def allowed() -> bool:
        return True

    assert broker.resume(SCOPE, key, allowed) == original
    assert broker.pages[SCOPE.app] is receipt
    assert backend.calls == [None]
    for scope in (
        replace(SCOPE, owner=8),
        replace(SCOPE, approval="retired"),
        replace(SCOPE, policy="different"),
    ):
        with pytest.raises(CommunityError, match="expired"):
            broker.resume(scope, key, allowed)
    with pytest.raises(CommunityError, match="expired"):
        broker.resume(SCOPE, key, lambda: False)
    assert backend.calls == [None] and backend.status_calls == 2
    replacement = broker.page(SCOPE, None, allowed)
    assert replacement["resumeKey"] != key
    with pytest.raises(CommunityError, match="expired"):
        broker.resume(SCOPE, key, allowed)


class GroupedMetadata(Metadata):
    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        result = super().lookup(artwork, owner, allowed, deadline, tags=tags)
        if artwork == 2 and result is not None:
            return replace(result, creator=101, username="Creator 1")
        return result


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_community_revalidates_a_retained_feed_before_restoring_it(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    edge = StatusFeed()
    edge.rows[None] = ([], None)
    service = Community(edge, GroupedMetadata())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], community=service
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    shots = Path("artifacts/foundation/community-reentry/captures")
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
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        management = page.get_by_role("navigation").get_by_role("button", name="App Manager")
        open_app = page.get_by_role("button", name="Open Community")
        management.click()
        page.get_by_role("button", name="Enable Community").click()
        open_app.click()
        expect(page.get_by_text("Community is temporarily unavailable.")).to_be_visible()
        assert not edge.calls
        edge.mode = "online"
        page.get_by_role("button", name="Try again").click()
        expect(page.get_by_text("No recommendations match", exact=False)).to_be_visible()
        assert edge.calls == [None]

        edge.rows[None] = (
            [row(1), {**row(2), "creatorId": 101}, *[row(i) for i in range(3, 9)]],
            "100",
        )
        edge.rows["100"] = ([row(i, 22) for i in range(8, 16)], None)
        page.get_by_role("button", name="Refresh recommendations").click()
        cards = page.locator(".community-cards .artist-card")
        expect(cards).to_have_count(7)
        with page.expect_response(lambda r: "&append=true&cursor=100" in r.url) as next_page:
            page.get_by_role("button", name="Load more recommendations").click()
        key = next_page.value.json()["resumeKey"]
        expect(cards).to_have_count(13)
        assert edge.calls == [None, None, "100"]
        page.get_by_label("Media on this page").select_option("image")
        expect(cards).to_have_count(12)
        first = cards.first.get_by_role("link", name="Open on Civitai", exact=False)
        expect(first).to_have_attribute("href", "https://civitai.com/images/1")
        cards.first.get_by_role("button", name="Browse older artwork").click()
        expect(first).to_have_attribute("href", "https://civitai.com/images/2")
        page.evaluate("window.scrollTo({top: 275, behavior: 'instant'})")
        offset = page.evaluate("scrollY")
        assert offset > 0
        endpoint = app.url + f"/api/app-community?app_id=community&resume={key}"
        assert outsider.get(endpoint).status_code == 401
        assert page.request.get(endpoint.replace(key, "a" * 32)).json() == {"state": "expired"}
        assert page.request.get(endpoint + "&notice=all").status == 422

        prior_status = edge.status_calls
        page.evaluate("""() => {
            window.resumeClicks = [];
            document.addEventListener('click', event => window.resumeClicks.push(
              [event.target.textContent, scrollY, document.documentElement.scrollHeight]
            ), true);
        }""")
        management.click()
        open_app.click()
        expect(cards).to_have_count(12)
        expect(first).to_have_attribute("href", "https://civitai.com/images/2")
        expect(page.get_by_label("Media on this page")).to_have_value("image")
        assert edge.status_calls == prior_status + 1 and edge.calls == [None, None, "100"]
        assert page.evaluate("scrollY") == offset, page.evaluate(
            "({ clicks: window.resumeClicks, current: scrollY, height: document.documentElement.scrollHeight })"
        )
        page.screenshot(path=shots / f"retained-{width}.png")

        management.click()
        with service.lock:
            old = service.pages["community"]
            service.pages["community"] = replace(old, expires=0)
        open_app.click()
        expect(cards).to_have_count(12)
        expect(first).to_have_attribute("href", "https://civitai.com/images/2")
        assert edge.calls == [None, None, "100", None, "100"]
        expect(page.get_by_label("Media on this page")).to_have_value("image")
        assert page.evaluate("scrollY") == offset

        management.click()
        edge.mode = "wrong-member"
        open_app.click()
        expect(page.get_by_text("Community needs a fresh sign-in.", exact=False)).to_be_visible()
        expect(cards).to_have_count(0)
        page.screenshot(path=shots / f"reconnect-{width}.png")
        assert edge.calls == [None, None, "100", None, "100"]
        edge.mode = "online"
        page.get_by_role("button", name="Try again").click()
        expect(cards).to_have_count(12)
        assert not errors, errors
        browser.close()
