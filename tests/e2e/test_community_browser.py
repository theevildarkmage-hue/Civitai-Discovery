"""Drive the independently installed Community app through its real local broker."""

import hashlib
import io
import json
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.artist_hiding import ArtistHiding
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArtwork, CommunityWire
from discovery_core.content_mirror import ContentMirror
from discovery_core.identity_models import CloudGrant, Renewal
from discovery_core.identity_transport import DiscoveryEdge, Transport
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import envelope

OWNER = 17
EDGE = "https://fixture-community.supabase.co/functions/v1/community-v1"
SOURCE = "https://image.civitai.com/fixture-community.png"
PROVIDER = "synthetic-provider-access"
SESSION = "sdc_" + "a" * 43


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_community_browses_reports_and_submits_without_a_hidden_preview(
    tmp_path: Path, width: int, height: int
) -> None:
    quota = {"limit": 3, "used": 0, "resetsAt": "2026-11-30T00:00:00Z"}
    operations: list[tuple[str, dict[str, object]]] = []
    media: list[str] = []
    ready = False
    hidden = False
    saves: list[object] = []
    hide_writes: list[object] = []
    pictures = {
        100: (21, "Aster", 1, "image"),
        101: (22, "Hidden Artist", 16, "video"),
        102: (23, "Second Page", 1, "image"),
    }

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal hidden
        if request.url.host == "fixture-community.supabase.co":
            assert str(request.url) == EDGE
            assert request.headers["authorization"] == "Bearer " + SESSION
            fields = json.loads(request.content)
            operation = fields.pop("operation")
            assert fields.pop("apiVersion") == 1
            operations.append((operation, fields))
            if operation == "status":
                return httpx.Response(
                    200,
                    json={
                        "apiVersion": 1,
                        "member": {"id": OWNER},
                        "development": False,
                        "quota": quota,
                        "beta": {
                            "available": ready,
                            "accessMode": "public",
                            "submissions": True,
                            "reporting": True,
                        },
                    },
                )
            if operation == "gallery":
                ids = [100, 101] if fields["cursor"] is None else [102]
                return httpx.Response(
                    200,
                    json={
                        "apiVersion": 1,
                        "feedVersion": 3,
                        "nextCursor": "19" if ids[0] == 100 else None,
                        "items": [
                            {
                                "imageId": ident,
                                "creatorId": pictures[ident][0],
                                "recommender": "Synthetic Member",
                                "submittedAt": "2026-11-26T12:00:00Z",
                            }
                            for ident in ids
                        ],
                    },
                )
            if operation == "report":
                assert fields == {"artwork": 100, "reason": "ownership"}
                return httpx.Response(200, json={"apiVersion": 1, "reported": True})
            assert fields["artwork"] == 101
            if operation == "recommend":
                assert len(fields["idempotencyKey"]) == 32
                used = quota["used"]
                assert isinstance(used, int)
                quota["used"] = used + 1
            return httpx.Response(200, json={"apiVersion": 1, "imageId": 101, "quota": quota})
        if request.url.host == "image.civitai.com":
            assert str(request.url) == SOURCE and "authorization" not in request.headers
            media.append(str(request.url))
            return httpx.Response(
                200, content=sample_image(), headers={"content-type": "image/png"}
            )
        assert request.url.host == "civitai.red"
        assert request.headers["authorization"] == "Bearer " + PROVIDER
        if request.url.path == "/api/v1/images":
            ident = int(request.url.params["imageId"])
            _, name, rating, kind = pictures[ident]
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": ident,
                            "username": name,
                            "type": kind,
                            "browsingLevel": rating,
                            "url": SOURCE,
                        }
                    ]
                },
            )
        action = request.url.path.rsplit("/", 1)[-1]
        if action == "collection.getAllUser":
            return envelope([{"id": 77, "name": "Community favorites", "userId": OWNER}])
        if action == "collection.saveItem":
            saves.append(json.loads(request.content)["json"])
            return envelope({"status": "added"})
        if action == "user.getCreator":
            assert json.loads(request.url.params["input"])["0"]["json"] == {"username": "Aster"}
            return httpx.Response(200, json=[envelope({"id": 21, "username": "Aster"}).json()])
        if action == "hiddenPreferences.getHidden":
            return envelope(
                {
                    "hiddenUsers": [{"id": 21, "username": "Aster"}] if hidden else [],
                    "blockedUsers": [],
                    "blockedByUsers": [],
                    "hiddenTags": [],
                    "hiddenImages": [],
                }
            )
        if action == "hiddenPreferences.toggleHidden":
            hide_writes.append(json.loads(request.content)["json"])
            hidden = True
            return envelope({"success": True})
        assert request.url.path == "/api/trpc/image.get"
        ident = json.loads(request.url.params["input"])["json"]["id"]
        owner, name, rating, kind = pictures[ident]
        return httpx.Response(
            200,
            json={
                "result": {
                    "data": {
                        "json": {
                            "id": ident,
                            "user": {"id": owner, "username": name},
                            "type": kind,
                            "nsfwLevel": rating,
                            "availability": "Public",
                            "ingestion": "Scanned",
                            "publishedAt": "2025-11-20T00:00:00Z",
                        }
                    }
                }
            },
        )

    expires = int(time.time()) + 3600
    grant = CloudGrant(
        session=SESSION,
        expires_at=expires,
        renewal=Renewal(
            credential="synthetic",
            expires_at=expires,
            absolute_expires_at=expires,
            device_key="synthetic",
        ),
    )
    transport = httpx.MockTransport(upstream)
    wire = CommunityWire(
        DiscoveryEdge(EDGE, "fixture", Transport(transport)),
        lambda owner: grant if owner == OWNER else None,
    )
    features = Community(wire, CommunityArtwork(lambda: (OWNER, PROVIDER), transport))
    mirror = ContentMirror(tmp_path, SocialGateway(lambda: (OWNER, PROVIDER), transport))
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as bundle:
        bundle.writestr("app.json", Path("modules/community/app.json").read_bytes())
    package = payload.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            community=features,
            content=mirror,
            collections=ArtworkCollections(lambda owner, _: (owner, PROVIDER), transport),
            artist_hiding=ArtistHiding(mirror, lambda owner: (owner, PROVIDER), transport),
        )

    artifact = Path("artifacts/p7/community")
    artifact.mkdir(parents=True, exist_ok=True)
    with (
        mirror.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_collection_grants=lambda: (True, True),
            fixture_user_grant=lambda: True,
            module_factory=registry,
            media=MediaRelay(transport),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {
                "name": "community.cadapp",
                "mimeType": "application/zip",
                "buffer": package,
            }
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        expect(page.get_by_text("Community is temporarily unavailable.")).to_be_visible()
        ready = True
        page.get_by_role("button", name="Try again").click()
        expect(
            page.get_by_text("0 of 3 recommendations used this UTC week", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("Hidden Artist")).to_have_count(0)
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=artifact / f"feed-{width}.png", full_page=True)
        card = page.get_by_role("button", name="Open artwork by Aster")
        expect(
            page.locator(
                '[data-sdk-component="artwork-card"][data-presentation="artwork"]', has=card
            )
        ).to_be_visible()
        more = page.get_by_label("More actions for Aster")
        more.click()
        page.get_by_role("button", name="Add image to collection").click()
        picker = page.get_by_role("dialog", name="Add image to collection")
        picker.get_by_role("button", name="Community favorites").click()
        expect(picker.get_by_role("status")).to_have_text("Added to Community favorites.")
        assert saves == [
            {
                "type": "Image",
                "imageId": 100,
                "collections": [{"collectionId": 77, "userId": OWNER}],
                "removeFromCollectionIds": [],
            }
        ]
        page.screenshot(path=artifact / f"collection-{width}.png")
        page.keyboard.press("Escape")
        card.click()
        dialog = page.get_by_role("dialog")
        dialog.locator("img").evaluate("(img) => img.decode()")
        dialog.get_by_label("Report reason").select_option("ownership")
        dialog.get_by_role("button", name="Send report").click()
        expect(dialog.get_by_text("Report recorded.")).to_be_visible()
        page.screenshot(path=artifact / f"report-{width}.png")
        page.keyboard.press("Escape")
        expect(card).to_be_focused()
        page.get_by_role("button", name="Next recommendations").click()
        expect(page.get_by_role("button", name="Open artwork by Second Page")).to_be_visible()
        expired = page.request.get(
            f"{app.url}/api/app-artwork-collections",
            params={"app_id": "community", "surface": "community", "artwork": "100"},
        )
        assert expired.status == 404
        page.get_by_label("Media on this page").select_option("video")
        expect(page.get_by_text("No recommendations match", exact=False)).to_be_visible()
        page.get_by_label("Civitai artwork URL or ID").fill("https://civitai.com/images/101")
        page.get_by_role("button", name="Review recommendation").click()
        expect(dialog.get_by_text("its preview is hidden", exact=False)).to_be_visible()
        expect(dialog.locator("img,video")).to_have_count(0)
        assert not any(action == "recommend" for action, _ in operations)
        assert len(media) == 1
        page.screenshot(path=artifact / f"hidden-review-{width}.png")
        dialog.get_by_role("button", name="Submit recommendation").click()
        expect(page.get_by_text("Recommendation submitted.", exact=False)).to_be_visible()
        expect(page.get_by_text("1 of 3 recommendations used", exact=False)).to_be_visible()
        assert [action for action, _ in operations].count("recommend") == 1
        page.get_by_label("Media on this page").select_option("all")
        more.click()
        page.get_by_role("button", name="Hide this artist").click()
        conceal = page.get_by_role("dialog", name="Hide this artist")
        page.screenshot(path=artifact / f"hide-artist-{width}.png")
        conceal.get_by_role("button", name="Hide artist on Civitai").click()
        expect(conceal).to_have_count(0)
        expect(card).to_have_count(0)
        expect(page.get_by_text("No recommendations match", exact=False)).to_be_visible()
        assert hide_writes == [
            {
                "kind": "user",
                "data": [{"id": 21, "username": "Aster"}],
                "hidden": True,
            }
        ]
        assert not errors
        browser.close()
