import base64
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from community_notice_fixture import Feed, Metadata
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, CommunityError, EdgeOperation
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import Route, expect, sync_playwright


class ReviewFeed(Feed):
    def __init__(self) -> None:
        super().__init__()
        self.rows = {None: ([], None)}
        self.attempts: list[tuple[object, object]] = []
        self.accepted: dict[object, object] = {}
        self.looked_up: list[object] = []
        self.lose_reply = True
        self.limit = False
        self.unlimited = False
        self.deny_submit = False

    def request(
        self,
        owner: int,
        operation: EdgeOperation,
        fields: dict[str, object],
    ) -> dict[str, object]:
        assert owner == 7
        if operation == "verify":
            target = fields["artwork"]
            self.looked_up.append(target)
            if target in self.accepted.values():
                raise CommunityError("duplicate")
            if self.limit:
                raise CommunityError("member-quota")
            return {"imageId": target}
        if operation == "recommend":
            ident, key = fields["artwork"], fields["idempotencyKey"]
            self.attempts.append((ident, key))
            if self.deny_submit:
                raise CommunityError("denied")
            self.accepted.setdefault(key, ident)
            if self.lose_reply:
                self.lose_reply = False
                raise CommunityError("unavailable")
            return {"imageId": ident, "quota": self.quota()}
        base = super().request(owner, operation, fields)
        return {**base, "quota": self.quota()} if operation == "status" else base

    def quota(self) -> dict[str, object]:
        if self.unlimited:
            return {
                "limit": None,
                "unlimited": True,
                "used": 4,
                "resetsAt": "2024-11-26T12:00:00Z",
            }
        return {"limit": 3, "used": len(self.accepted), "resetsAt": "2024-11-26T12:00:00Z"}


class ReviewMedia(Metadata):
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
        if base is not None and base.media == "video":
            return replace(base, source="https://image.civitai.com/fixture/a.webm")
        return base


@pytest.mark.parametrize(
    ("width", "height", "theme"),
    [(1440, 900, "dark"), (768, 1024, "light"), (390, 844, "dark")],
)
def test_visible_review_requires_media_and_retries_the_same_confirmed_intent(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    edge = ReviewFeed()
    metadata = ReviewMedia()
    service = Community(edge, metadata)
    clip = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], community=service
        )

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and request.url.host == "image.civitai.com"
        video = request.url.path.endswith(".webm")
        return httpx.Response(
            200,
            content=clip if video else sample_image(),
            headers={"content-type": "video/webm" if video else "image/png"},
        )

    captures = Path("artifacts/foundation/community-review/captures")
    captures.mkdir(parents=True, exist_ok=True)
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
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        field = page.get_by_label("Civitai artwork URL or ID")
        review = page.get_by_role("button", name="Review recommendation")
        dialog = page.get_by_role("dialog", name="Review recommendation")
        submit = dialog.get_by_role("button", name="Submit recommendation", exact=True)
        field.fill("https://civitai.com.invalid/images/2")
        review.click()
        expect(page.get_by_text("Enter a Civitai artwork link", exact=False)).to_be_visible()
        assert not edge.looked_up
        page.clock.install()

        held: list[Route] = []
        community = "**/api/app-community?app_id=community"

        def delay_first(route: Route) -> None:
            if route.request.post_data_json == {"action": "verify", "artwork": 1}:
                held.append(route)
            else:
                route.continue_()

        page.route(community, delay_first)
        field.fill("1")
        with page.expect_request(lambda request: request.method == "PUT"):
            review.click()
        assert len(held) == 1
        with page.expect_event(
            "requestfailed", predicate=lambda request: request.method == "PUT"
        ) as aborted:
            field.fill("https://www.civitai.red/images/2")
        assert aborted.value.failure == "net::ERR_ABORTED"
        old = held.pop()
        old.fulfill(
            json={
                "state": "review",
                "item": {"artwork": 1, "creator": "Stale fixture", "media": "image"},
                "previewHidden": True,
                "intent": "a" * 32,
            }
        )
        page.unroute(community)
        expect(dialog).to_be_visible()
        expect(dialog.get_by_text("Stale fixture", exact=False)).to_have_count(0)
        expect(submit).to_have_count(0)
        assert not edge.looked_up

        page.route(
            "**/api/app-media?*",
            lambda route: route.fulfill(status=503, body="isolated preview failure"),
            times=1,
        )
        with page.expect_request(
            lambda request: (
                request.method == "PUT"
                and request.post_data_json == {"action": "verify", "artwork": 2}
            )
        ):
            page.clock.run_for(550)
        expect(dialog.get_by_text("Creator 2", exact=False)).to_be_visible()
        expect(dialog.get_by_text("Civitai image 2 · PG")).to_be_visible()
        expect(submit).to_be_disabled()
        expect(dialog.get_by_text("This preview did not load.")).to_be_visible()
        assert not edge.attempts and edge.looked_up == [2]
        page.screenshot(path=captures / f"unavailable-{width}.png")
        dialog.get_by_role("button", name="Reload artwork preview").click()
        expect(submit).to_be_enabled()
        assert dialog.locator("img").evaluate("source => source.naturalWidth") > 0
        submit.click()
        expect(
            dialog.get_by_text("Community could not confirm the result.", exact=False)
        ).to_be_visible()
        retry = dialog.get_by_role("button", name="Retry this recommendation")
        expect(retry).to_be_enabled()
        assert len(edge.attempts) == len(edge.accepted) == 1
        page.screenshot(path=captures / f"unconfirmed-{width}.png")
        retry.click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_text("Recommendation submitted.", exact=False)).to_be_visible()
        assert edge.attempts[0] == edge.attempts[1] and len(edge.accepted) == 1

        edge.deny_submit = True
        field.fill("3")
        review.click()
        expect(submit).to_be_enabled()
        submit.click()
        expect(
            page.get_by_text("This verified account cannot access this Community operation.")
        ).to_be_visible()
        expect(retry).to_have_count(0)
        expect(submit).to_be_disabled()
        assert len(edge.attempts) == 3 and len(edge.accepted) == 1
        page.screenshot(path=captures / f"denied-{width}.png")
        edge.deny_submit = False

        field.fill("2")
        review.click()
        expect(page.get_by_text("This artwork has already been recommended.")).to_be_visible()
        expect(submit).to_have_count(0)
        edge.limit = True
        field.fill("3")
        review.click()
        expect(
            page.get_by_text("You’ve used all three recommendations", exact=False)
        ).to_be_visible()
        edge.limit = False
        field.fill("10")
        with page.expect_response(
            lambda response: (
                response.request.method == "PUT"
                and response.request.post_data_json == {"action": "verify", "artwork": 10}
            )
        ) as hidden:
            review.click()
        assert hidden.value.json()["item"] == {"artwork": 10, "media": "image"}
        assert "reviewRating" not in hidden.value.json()
        expect(dialog.get_by_text("its preview is hidden", exact=False)).to_be_visible()
        expect(dialog.locator("img,video")).to_have_count(0)
        expect(submit).to_be_enabled()
        dialog.get_by_role("button", name="Close").click()
        field.fill("11")
        review.click()
        expect(submit).to_be_enabled()
        assert dialog.locator("video").evaluate("source => source.videoWidth") > 0
        assert dialog.locator("video").evaluate("source => source.paused")
        assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth + 1")
        assert len(edge.attempts) == 3 and not problems, problems
        dialog.get_by_role("button", name="Close").click()
        edge.unlimited = True
        page.reload()
        expect(
            page.get_by_text(
                "4 recommendations this UTC week. No personal weekly limit.", exact=False
            )
        ).to_be_visible()
        assert len(edge.attempts) == 3 and not problems, problems
        output = Path("artifacts/foundation/community-quota")
        output.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=output / f"unlimited-{width}.png")
        browser.close()
