from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityError, EdgeOperation
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import Page, ViewportSize, expect, sync_playwright


class ReportingFeed(Feed):
    def __init__(self) -> None:
        super().__init__()
        self.rows = {None: ([row(1)], None)}
        self.can_report = True
        self.attempts: list[object] = []
        self.records: dict[object, object] = {}

    def request(
        self,
        owner: int,
        operation: EdgeOperation,
        fields: dict[str, object],
    ) -> dict[str, object]:
        assert owner == 7
        if operation == "report":
            self.attempts.append(fields)
            if len(self.attempts) == 1:
                raise CommunityError("busy")
            duplicate = fields["artwork"] in self.records
            self.records.setdefault(fields["artwork"], fields["reason"])
            return {"reported": True, "duplicate": duplicate}
        value = super().request(owner, operation, fields)
        if operation == "status":
            return {
                **value,
                "beta": {
                    "available": True,
                    "accessMode": "public",
                    "submissions": False,
                    "reporting": self.can_report,
                },
            }
        return value


@pytest.mark.parametrize(
    ("width", "height", "theme"),
    [(1440, 900, "dark"), (768, 1024, "light")],
)
def test_report_retry_is_explicit_and_does_not_replace_the_deck_or_use_quota(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    feed = ReportingFeed()
    broker = Community(feed, Metadata())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            community=broker,
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    captures = Path("artifacts/foundation/community-review/reports")
    captures.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        errors: list[str] = []

        def start(page: Page, *, enable: bool) -> None:
            page.on("pageerror", lambda error: errors.append(error.message))
            page.goto(app.url)
            page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
            if enable:
                page.get_by_role("button", name="Enable Community").click()
            page.get_by_role("button", name="Open Community").click()
            expect(page.get_by_text("0 of 3 recommendations used", exact=False)).to_be_visible()
            expect(page.get_by_role("button", name="Review recommendation")).to_have_count(0)

        viewport: ViewportSize = {"width": width, "height": height}
        page = browser.new_page(
            viewport=viewport, color_scheme=theme, extra_http_headers=app.headers
        )
        start(page, enable=True)
        card = page.get_by_role("button", name="Open artwork by Creator 1")
        proof = card.element_handle()
        assert proof
        card.click()
        dialog = page.get_by_role("dialog")
        choice = dialog.get_by_label("Report reason")
        assert choice.locator("option").evaluate_all("items => items.map(item => item.value)") == [
            "inappropriate",
            "abuse",
            "ownership",
            "unavailable",
        ]
        choice.select_option("ownership")
        dialog.get_by_role("button", name="Send report").click()
        expect(dialog.get_by_text("Community is busy.", exact=False)).to_be_visible()
        expect(choice).to_be_disabled()
        assert len(feed.attempts) == 1 and not feed.records and feed.calls == [None]
        dialog.get_by_role("button", name="Try report again").click()
        expect(dialog.get_by_text("Report recorded.")).to_be_visible()
        assert feed.attempts[0] == feed.attempts[1] and feed.records == {1: "ownership"}
        page.screenshot(path=captures / f"accepted-{width}.png")
        dialog.get_by_role("button", name="Close").click()
        assert proof.evaluate("element => element.isConnected") and feed.calls == [None]
        expect(page.get_by_text("0 of 3 recommendations used", exact=False)).to_be_visible()
        card.click()
        expect(dialog.get_by_role("button", name="Send report")).to_be_disabled()
        assert len(feed.attempts) == 2
        second = browser.new_page(
            viewport=viewport, color_scheme=theme, extra_http_headers=app.headers
        )
        start(second, enable=False)
        second.get_by_role("button", name="Open artwork by Creator 1").click()
        other = second.get_by_role("dialog")
        other.get_by_role("button", name="Send report").click()
        expect(other.get_by_text("This report was already recorded.")).to_be_visible()
        assert len(feed.attempts) == 3 and feed.records == {1: "ownership"}
        other.get_by_role("button", name="Close").click()
        feed.can_report = False
        second.get_by_role("button", name="Refresh recommendations").click()
        second.get_by_role("button", name="Open artwork by Creator 1").click()
        expect(other.get_by_role("button", name="Send report")).to_have_count(0)
        blocked = second.request.put(
            app.url + "/api/app-community?app_id=community",
            headers={"Origin": app.url},
            data={"action": "report", "artwork": 1, "reason": "abuse"},
        )
        assert blocked.json() == {"state": "read-only"}
        assert len(feed.attempts) == 3 and not errors
        browser.close()
