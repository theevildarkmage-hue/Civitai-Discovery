import hashlib
import io
import json
import re
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.artwork_facts import ArtworkDetailService
from discovery_core.content_mirror import ContentMirror
from discovery_core.content_policy import normalize_controls
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import DAY, gallery_fixture, sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_artwork_details_follow_the_live_carousel_and_revalidate_provider_rating(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET creator_id=719,creator='DailyTotal' WHERE id IN (1,2)")
    calls: list[tuple[str, int]] = []
    busy = False
    restricted: set[int] = set()

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com"
        assert "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def provider(request: httpx.Request) -> httpx.Response:
        operation = request.url.path.rsplit("/", 1)[-1]
        assert request.url.host == "civitai.red"
        item = json.loads(request.url.params["input"])["0"]["json"]
        ident = item["id"]
        assert ident in (1, 2, 3)
        calls.append((operation, ident))
        if busy:
            return httpx.Response(503)
        if operation == "tag.getVotableTags":
            assert item["type"] == "image"
            tags = {
                1: [],
                2: [{"id": 123, "name": "Portrait"}],
                3: [{"id": "wrong", "name": "This is not verified tag evidence"}],
            }[ident]
            return httpx.Response(200, json=[envelope(tags).json()])
        assert operation == "image.get"
        data = {
            "id": ident,
            "user": {
                "id": 720 if ident == 3 else 719,
                "username": "SingleHit" if ident == 3 else "DailyTotal",
            },
            "nsfwLevel": 16 if ident in restricted else 1,
            "availability": "Public",
            "ingestion": "Scanned",
            "width": 768,
            "height": 1024,
            "createdAt": "2024-11-03T16:55:00Z",
            "stats": {"reactionCount": 43 if ident == 2 else 72},
            "baseModel": "Example model",
            "meta": {
                "meta": {
                    "prompt": f"Artwork {ident}\nA bright <fixture> moon.",
                    "negativePrompt": "No clouds",
                    "steps": 24,
                    "sampler": "Example sampler",
                    "resources": [{"name": "Sample embedding", "url": "not exposed"}],
                }
            },
        }
        return httpx.Response(200, json=[envelope(data).json()])

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    rules = normalize_controls(
        {
            "__v": 2,
            "hiddenUsers": [],
            "blockedUsers": [],
            "blockedByUsers": [],
            "hiddenImages": [],
            "hiddenImagesImplicit": [],
            "hiddenTags": [],
        },
        OWNER,
        "a" * 32,
        int(time.time()),
    )
    (tmp_path / "content-controls.json").write_text(rules.model_dump_json(), encoding="utf-8")
    content = ContentMirror(tmp_path, wire)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            content=content,
            artwork_details=ArtworkDetailService(wire),
        )

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            permissions=["clipboard-read", "clipboard-write"],
            color_scheme="dark" if width == 1440 else "light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": package}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        artist = page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        modal = page.get_by_role("dialog")
        panel = modal.locator("#app-detail-facts")
        screenshot = Path("artifacts/foundation/artwork-facts")
        screenshot.mkdir(parents=True, exist_ok=True)
        expect(artist).to_be_visible()
        for invalid in (
            {"app_id": "daily-gallery", "artwork": "987", "day": DAY.isoformat()},
            {"app_id": "daily-gallery", "artwork": "2", "history": "true"},
            {"app_id": "daily-gallery", "artwork": "2", "community": "true"},
        ):
            denied = page.request.get(f"{app.url}/api/app-artwork-facts", params=urlencode(invalid))
            assert denied.status == 404
        assert not calls
        artist.click()
        expect(panel.get_by_text("Example model", exact=True)).to_be_visible()
        expect(panel.get_by_text("768 × 1024", exact=True)).to_be_visible()
        expect(panel.get_by_text("portrait", exact=True)).to_be_visible()
        expect(panel.locator(".sdk-artwork-tags > li")).to_have_text(["portrait"])
        expect(panel.get_by_text("Creator artworks", exact=True)).to_be_visible()
        expect(panel.locator("time")).to_have_attribute("datetime", "2024-11-03T16:55:00.000Z")
        expect(panel.get_by_role("link", name="Open on Civitai")).to_have_attribute(
            "href", "https://civitai.com/images/2"
        )
        expect(panel.get_by_text("A bright <fixture> moon.", exact=False)).to_be_visible()
        expect(panel.locator("fixture")).to_have_count(0)
        assert calls == [("image.get", 2), ("tag.getVotableTags", 2)]
        first_seen = ContentMirror(tmp_path, wire).tag_cache[2].observed
        assert first_seen is not None
        page.screenshot(path=screenshot / f"details-overview-{width}.png")
        panel.get_by_role("button", name="Copy prompt").click()
        expect(panel.get_by_text("Prompt copied.", exact=True)).to_be_visible()
        assert (
            page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")
            == "Artwork 2\nA bright <fixture> moon."
        )
        panel.get_by_text("Generation settings and resources", exact=True).click()
        expect(panel.get_by_text("Sample embedding", exact=True)).to_be_visible()
        expect(panel.get_by_text("No clouds", exact=True)).to_be_visible()
        expect(panel.get_by_text("24", exact=True)).to_be_visible()
        assert "not exposed" not in panel.inner_text()
        assert panel.evaluate("(el) => el.scrollHeight > el.clientHeight")
        before = modal.locator("#app-detail-media").bounding_box()
        panel.get_by_text("Sample embedding", exact=True).scroll_into_view_if_needed()
        after = modal.locator("#app-detail-media").bounding_box()
        assert before and after and abs(before["y"] - after["y"]) < 1
        expect(modal.get_by_role("button", name="Close detail")).to_be_in_viewport()
        page.screenshot(path=screenshot / f"details-{width}.png")
        page.keyboard.press("Escape")
        expect(artist).to_be_focused()

        pending: list[Route] = []
        route = re.compile(r"/api/app-artwork-facts\?.*\bartwork=2(?:&|$)")
        page.route(route, lambda held: pending.append(held))
        artist.click()
        expect(panel.get_by_text("Loading artwork information…")).to_be_visible()
        expect(panel.get_by_role("link")).to_have_count(0)
        modal.get_by_role("button", name="Older artwork").click()
        expect(panel.get_by_text("Artwork 1", exact=False)).to_be_visible()
        expect(panel.get_by_text("No tags", exact=True)).to_be_visible()
        assert len(pending) == 1
        held = pending.pop()
        held.fulfill(response=held.fetch())
        expect(panel.get_by_text("Artwork 1", exact=False)).to_be_visible()
        expect(panel.get_by_text("Artwork 2", exact=False)).to_have_count(0)
        assert calls.count(("tag.getVotableTags", 2)) == 1
        reread = ContentMirror(tmp_path, wire).tag_cache
        assert reread[2].observed == first_seen and not reread[1].names
        expect(panel.get_by_role("link", name="Open on Civitai")).to_have_attribute(
            "href", "https://civitai.com/images/1"
        )
        page.unroute(route)
        page.keyboard.press("Escape")
        busy = True
        artist.click()
        retry = panel.get_by_role("button", name="Retry artwork information")
        expect(retry).to_be_visible()
        busy = False
        retry.click()
        expect(panel.get_by_text("Artwork 1", exact=False)).to_be_visible()
        page.keyboard.press("Escape")
        page.get_by_role("button", name="Open artwork by SingleHit", exact=True).click()
        expect(panel.get_by_text("Tags unavailable", exact=True)).to_be_visible()
        expect(panel.get_by_text("This is not verified tag evidence")).to_have_count(0)
        assert 3 not in ContentMirror(tmp_path, wire).tag_cache
        page.keyboard.press("Escape")
        restricted.update({2, 3})
        card = page.locator(".artist-card", has=artist)
        card.get_by_role("button", name="Browse newer artwork").click()
        expect(card.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href", "https://civitai.com/images/2"
        )
        neighbor = page.get_by_role("button", name="Open artwork by NewestTie", exact=True)
        neighbor.evaluate("element => element.setAttribute('data-retained', 'true')")
        pending_creator: list[Route] = []
        page.route("**/api/app-gallery-creator?*", lambda held: pending_creator.append(held))
        artist.focus()
        scroll_before = page.evaluate("scrollY")
        with page.expect_response(lambda response: bool(route.search(response.url))) as checked:
            artist.press("Enter")
        response = checked.value
        assert response.status == 404 and "Example model" not in response.text()
        assert response.json()["detail"]["code"] == "artwork-filtered"
        expect(
            panel.get_by_text("This artwork is outside your current content controls.")
        ).to_be_visible()
        expect(panel.get_by_role("link")).to_have_count(0)
        expect(modal.get_by_role("button", name="Older artwork")).to_have_count(0)
        expect(modal.locator("#app-detail-media").locator("video, img")).to_have_count(0)
        expect(panel.get_by_text("Example model", exact=True)).to_have_count(0)
        expect(card.locator(".artist-preview img, .artist-preview video")).to_have_count(0)
        expect(card.locator(".artist-footer a")).not_to_have_attribute("href", re.compile(".*"))
        assert len(pending_creator) == 1
        replacement = pending_creator.pop()
        assert "creator=DailyTotal" in replacement.request.url
        assert "artwork=" not in replacement.request.url
        replacement.fulfill(response=replacement.fetch())
        expect(card.locator(".artist-footer a")).to_have_attribute(
            "href", "https://civitai.com/images/1"
        )
        expect(card.get_by_text("1 of 1 · image", exact=True)).to_have_count(1)
        expect(neighbor).to_have_attribute("data-retained", "true")
        assert page.evaluate("scrollY") == scroll_before
        assert (
            page.request.get(
                f"{app.url}/api/app-gallery-artwork",
                params={
                    "app_id": "daily-gallery",
                    "day": DAY.isoformat(),
                    "artwork": 2,
                    "step": "older",
                },
            ).status
            == 404
        )
        assert (
            page.request.get(
                f"{app.url}/api/app-media",
                params={"app_id": "daily-gallery", "day": DAY.isoformat(), "artwork": 2},
            ).status
            == 404
        )
        assert ContentMirror(tmp_path, wire).rating_cache is not None
        page.screenshot(path=screenshot / f"details-filtered-{width}.png")
        page.keyboard.press("Escape")
        expect(artist).to_be_focused()
        page.screenshot(path=screenshot / f"filtered-replacement-{width}.png")
        before_calls = len(calls)
        uncached_filtered = page.request.get(
            f"{app.url}/api/app-artwork-facts",
            params={"app_id": "daily-gallery", "day": DAY.isoformat(), "artwork": "3"},
        )
        assert uncached_filtered.status == 404
        assert calls[before_calls:] == [("image.get", 3)]
        scope = {
            "app_id": "daily-gallery",
            "day": DAY.isoformat(),
            "creator": "SingleHit",
            "position": "1",
        }
        creator_endpoint = f"{app.url}/api/app-gallery-creator"
        assert httpx.get(creator_endpoint, params=scope, trust_env=False).status_code == 401
        exhausted = page.request.get(creator_endpoint, params=urlencode(scope))
        assert exhausted.ok and exhausted.json() == {"exhausted": True}
        assert not errors
        browser.close()
