import hashlib
import io
import json
import re
import zipfile
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from action_fixture import ActionProvider
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.card_metadata import CardMetadata
from discovery_core.content_mirror import ContentMirror
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import CDN, sample_image
from playwright.sync_api import expect, sync_playwright
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_prepare_recommendations_and_open_emerging(tmp_path: Path, width: int, height: int) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    with archive.archive.write() as database:
        database.execute("UPDATE metadata SET thumbnail=? WHERE id IN (3, 12)", (CDN,))
        database.execute(
            "UPDATE metadata SET creator='SingleHit', creator_id=702, rating=1, reactions=900 WHERE id=7"
        )
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as output:
        output.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    prebuilt = package.getvalue()
    calls: list[httpx.Request] = []
    decoration_reads: list[str] = []
    release = Event()

    def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if "user.getCreator" in request.url.path:
            assert release.wait(timeout=6)
        return recommendation_provider(request)

    def preview(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def decorations(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.method == "GET"
        payload = json.loads(request.url.params["input"])
        if request.url.path.rsplit("/", 1)[-1].startswith("user.getCreator"):
            decoration_reads.extend(row["json"]["username"] for row in payload.values())
            profiles = [
                {"id": 702, "username": "SingleHit", "stats": {"followerCountAllTime": 999}}
                if row["json"]["username"] == "SingleHit"
                else None
                for row in payload.values()
            ]
        else:
            assert request.url.path.rsplit("/", 1)[-1].startswith("image.get")
            profiles = [{"id": row["json"]["id"], "reactions": []} for row in payload.values()]
        return httpx.Response(200, json=[envelope(item).json() for item in profiles])

    wire = SocialGateway(credentials, httpx.MockTransport(transport))
    personal = SocialSnapshots(tmp_path / "social-signals.json", wire)
    counts = FollowerCounts(tmp_path / "counts.sqlite")
    recommend = Recommendations(archive, wire, counts)
    metadata = CardMetadata(SocialGateway(credentials, httpx.MockTransport(decorations)), counts)
    content = ContentMirror(tmp_path, wire)
    content.accept_rating(OWNER, 7, 16)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            archive,
            personal,
            recommend,
            card_metadata=metadata,
            content=content,
            actions=GalleryActions(ActionWire(credentials, httpx.MockTransport(ActionProvider()))),
        )

    with (
        personal.running(),
        recommend.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(preview)),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="dark" if width == 1440 else "light",
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response",
            lambda reply: errors.append(str(reply.status)) if reply.status >= 400 else None,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Prepare artist recommendations from read-only activity", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(page.get_by_text("999 followers", exact=True)).to_be_visible()
        assert decoration_reads.count("SingleHit") == 1
        view = page.get_by_label("Gallery view")
        view.select_option("for-you")
        expect(page.get_by_role("heading", name="For You")).to_be_visible()
        expect(page.get_by_text("Import your follows and reactions", exact=False)).to_be_visible()
        assert not calls
        page.get_by_role("button", name="Import follows and reactions").click()
        expect(page.get_by_role("button", name="Prepare recommendations")).to_be_enabled()
        expect(page.get_by_text("Showing a preliminary order", exact=False)).to_be_visible()
        preliminary = page.locator(".gallery-card")
        expect(preliminary).to_have_count(12)
        first_visible = preliminary.first.get_attribute("aria-label")
        preliminary.first.evaluate("node => node.dataset.acceptanceMount = 'preliminary'")
        assert len(calls) == 2

        target = Path("artifacts/foundation/rank-stability")
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=target / f"pending-{width}.png", full_page=True)
        endpoint = "/api/app-gallery-recommendation?app_id=daily-gallery&view=for-you"
        assert client.get(endpoint).status_code == 401
        assert client.put(endpoint, headers={"Origin": app.url}).status_code == 401
        assert (
            client.put(
                endpoint, headers={**app.headers, "Origin": "https://elsewhere.invalid"}
            ).status_code
            == 403
        )
        page.get_by_role("button", name="Prepare recommendations").click()
        expect(
            page.get_by_text("Preparing recommendations for this archive window.")
        ).to_be_visible()
        with page.expect_response(
            lambda response: (
                "/api/app-gallery-recommendation?" in response.url
                and response.request.method == "GET"
                and "view=for-you" in response.url
            ),
        ) as poll:
            expect(preliminary.first).to_have_attribute("data-acceptance-mount", "preliminary")
        progress = poll.value.json()
        assert progress["provisional"] is True and progress["refreshing"] is True
        assert "cards" not in progress and "counts" not in progress
        expect(preliminary.first).to_have_attribute("data-acceptance-mount", "preliminary")
        assert preliminary.first.get_attribute("aria-label") == first_visible
        release.set()
        expect(page.get_by_text("Some signals could not be matched.", exact=False)).to_be_visible()
        assert all(
            row["json"]["id"] != 702
            for call in calls
            if "user.getCreator" in call.url.path
            for row in json.loads(call.url.params["input"]).values()
        )
        assert all(
            row["json"]["id"] != 7
            for call in calls
            if "tag.getVotableTags" in call.url.path or "image.getResources" in call.url.path
            for row in json.loads(call.url.params["input"]).values()
        )
        first = page.locator(".gallery-card").first
        expect(first).to_have_accessible_name("Open artwork by SingleHit")
        expect(first).to_have_accessible_description(re.compile("^Similar to your work"))
        footer = first.locator("../..").locator(".artist-footer")
        expect(footer.get_by_text("1 of 1 · image", exact=True)).to_be_visible()
        badge = first.get_by_text("Similar to your work")
        expect(badge).to_have_attribute("title", re.compile("Shared creative signals: luminous"))
        action = first.locator("..").get_by_role("button", name="Follow or react")
        expect(action).to_be_visible()
        badge_bounds, action_bounds = badge.bounding_box(), action.bounding_box()
        assert badge_bounds and action_bounds
        assert badge_bounds["y"] > action_bounds["y"] + action_bounds["height"]
        expect(page.locator(".gallery-card").nth(1)).to_have_accessible_name(
            "Open artwork by Extra 12"
        )
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=target / f"for-you-{width}.png", full_page=True)
        first.locator("../..").screenshot(path=target / f"representative-{width}.png")
        first.click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Collection record 3", exact=False)).to_be_visible()
        page.keyboard.press("Escape")
        expect(first).to_be_focused()
        total_calls = len(calls)
        before_page = page.locator(".gallery-card").evaluate_all(
            "cards => cards.map(card => card.getAttribute('aria-label'))"
        )
        page.get_by_role("button", name="Next page").click()
        expect(page.get_by_text("Artists 13–17", exact=False)).to_be_visible()
        next_page = page.locator(".gallery-card").evaluate_all(
            "cards => cards.map(card => card.getAttribute('aria-label'))"
        )
        assert len(before_page) == 12 and len(next_page) == 5
        assert set(before_page).isdisjoint(next_page)
        page.get_by_role("button", name="Previous page").click()
        expect(first).to_have_accessible_name("Open artwork by SingleHit")

        view.select_option("emerging")
        expect(page.locator(".gallery-card")).to_have_count(3)
        expect(page.get_by_text("999 followers", exact=True)).to_be_visible()
        expect(page.locator(".gallery-card").nth(2)).to_have_accessible_name(
            "Open artwork by EveningCreator"
        )
        expect(
            page.locator(".gallery-card").nth(1).get_by_text("Familiar favorite")
        ).to_be_visible()
        expect(page.locator(".gallery-card").nth(2).get_by_text("Emerging match")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by DailyTotal")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by Former Spelling")).to_have_count(0)
        assert len(calls) == total_calls
        page.screenshot(path=target / f"emerging-{width}.png", full_page=True)

        page.get_by_label("Chicago time").select_option("evening")
        page.get_by_role("button", name="Show artists").click()
        expect(page.get_by_role("button", name="Prepare recommendations")).to_be_enabled()
        expect(page.locator(".gallery-card")).to_have_count(0)
        assert len(calls) == total_calls
        assert not errors
        browser.close()
