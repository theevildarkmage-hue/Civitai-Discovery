"""Drive the independently installed Community app through its real local broker."""

import base64
import hashlib
import io
import json
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from action_fixture import ActionProvider
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.artist_hiding import ArtistHiding
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.artwork_facts import ArtworkDetailService
from discovery_core.card_metadata import CardMetadata
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArtwork, CommunityWire
from discovery_core.content_mirror import ContentMirror
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.gallery_seen import SeenStore
from discovery_core.identity_models import CloudGrant, Renewal
from discovery_core.identity_transport import DiscoveryEdge, Transport
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import credentials, envelope

OWNER = 17
EDGE = "https://fixture-community.supabase.co/functions/v1/community-v1"
SOURCE = "https://image.civitai.com/fixture-community.png"
GROUPED_SOURCE = "https://image.civitai.com/fixture-alternate.png"
AVATAR = "https://image.civitai.com/fixture-avatar.png"
VIDEO = "https://image.civitai.com/fixture/current/original=true/community.webm"
POSTER = (
    "https://image.civitai.com/fixture/current/anim=false,transcode=true,width=768/community.webm"
)
PROVIDER = "synthetic-provider-access"
SESSION = "sdc_" + "a" * 43


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_community_browses_reports_and_submits_without_a_hidden_preview(
    tmp_path: Path, width: int, height: int
) -> None:
    quota = {"limit": 3, "used": 0, "resetsAt": "2026-11-30T00:00:00Z"}
    operations: list[tuple[str, dict[str, object]]] = []
    media: list[str] = []
    touched_videos: list[str] = []
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_text())
    account_reactions = ActionProvider(creator=21, artwork=100)
    account_reactions.reactions.add("Heart")
    grouped_reactions = ActionProvider(creator=21, artwork=104)
    grouped_reactions.reactions.add("Laugh")
    action_clock = [1.0]
    media_clock = [1.0]
    avatars: list[str] = []
    decorated: list[tuple[str, ...]] = []
    reaction_batches: list[tuple[int, ...]] = []
    ready = False
    hidden = False
    restricted_details: set[int] = set()
    group_next_page = False
    grouped_media_missing = False
    saves: list[object] = []
    hide_writes: list[object] = []
    pictures = {
        100: (21, "Aster", 1, "image"),
        101: (22, "Hidden Artist", 16, "video"),
        102: (23, "Second Page", 1, "image"),
        103: (24, "Juniper", 1, "video"),
        104: (21, "Aster", 1, "image"),
    }

    def action_provider(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "reaction.getMyImageReactions":
            ids = json.loads(request.url.params["input"])["json"]["imageIds"]
            if ids == [104]:
                return grouped_reactions(request)
        elif endpoint == "reaction.toggle":
            if json.loads(request.content)["json"]["entityId"] == 104:
                return grouped_reactions(request)
        elif endpoint == "image.get":
            if json.loads(request.url.params["input"])["0"]["json"]["id"] == 104:
                return grouped_reactions(request)
        return account_reactions(request)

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
                initial = fields["cursor"] is None
                ids = [100, 101, 103] if initial else [100, 104, 102] if group_next_page else [102]
                return httpx.Response(
                    200,
                    json={
                        "apiVersion": 1,
                        "feedVersion": 3,
                        "nextCursor": "19" if initial else None,
                        "items": [
                            {
                                "imageId": ident,
                                "creatorId": pictures[ident][0],
                                "recommender": "Second Member"
                                if ident == 104
                                else (
                                    "Repeated credit"
                                    if ident == 100 and not initial
                                    else "Synthetic Member"
                                ),
                                "submittedAt": "2026-11-25T12:00:00Z"
                                if ident == 104
                                else "2026-11-26T12:00:00Z",
                            }
                            for ident in ids
                        ],
                    },
                )
            if operation == "report":
                assert fields == (
                    {"artwork": 104, "reason": "abuse"}
                    if group_next_page
                    else {"artwork": 100, "reason": "ownership"}
                )
                return httpx.Response(200, json={"apiVersion": 1, "reported": True})
            assert fields["artwork"] == 101
            if operation == "recommend":
                assert len(fields["idempotencyKey"]) == 32
                used = quota["used"]
                assert isinstance(used, int)
                quota["used"] = used + 1
            return httpx.Response(200, json={"apiVersion": 1, "imageId": 101, "quota": quota})
        if request.url.host == "image.civitai.com":
            assert "authorization" not in request.headers
            assert "cookie" not in request.headers
            if str(request.url) in (VIDEO, POSTER):
                touched_videos.append(str(request.url))
                if str(request.url) == VIDEO:
                    return httpx.Response(
                        200, content=video, headers={"content-type": "video/webm"}
                    )
                return httpx.Response(
                    200, content=sample_image(), headers={"content-type": "image/png"}
                )
            if str(request.url) == GROUPED_SOURCE and grouped_media_missing:
                return httpx.Response(410)
            assert str(request.url) in (SOURCE, AVATAR, GROUPED_SOURCE)
            (avatars if str(request.url) == AVATAR else media).append(str(request.url))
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
                            "url": VIDEO
                            if ident == 103
                            else GROUPED_SOURCE
                            if ident == 104
                            else SOURCE,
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
        if all(method == "user.getCreator" for method in action.split(",")):
            names = tuple(
                row["json"]["username"] for row in json.loads(request.url.params["input"]).values()
            )
            decorated.append(names)
            profiles = {
                "Aster": {
                    "id": 21,
                    "username": "Aster",
                    "profilePicture": {"url": AVATAR},
                    "stats": {"followerCountAllTime": 777},
                },
                "Second Page": {
                    "id": 23,
                    "username": "Second Page",
                    "stats": {"followerCountAllTime": 0},
                },
                "Juniper": {"id": 24, "username": "Juniper", "stats": {"followerCountAllTime": 20}},
            }
            assert all(name in profiles for name in names)
            return httpx.Response(200, json=[envelope(profiles[name]).json() for name in names])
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
        if action == "tag.getVotableTags":
            return httpx.Response(200, json=[envelope([{"id": 11, "name": "Illustration"}]).json()])
        if request.url.params.get("batch") == "1":
            assert all(method == "image.get" for method in action.split(","))
            ids_in_batch = tuple(
                row["json"]["id"] for row in json.loads(request.url.params["input"]).values()
            )
            reaction_batches.append(ids_in_batch)
            return httpx.Response(
                200,
                json=[
                    envelope(
                        {
                            "id": ident,
                            "user": {"id": pictures[ident][0], "username": pictures[ident][1]},
                            "availability": "Public",
                            "ingestion": "Scanned",
                            "nsfwLevel": 16 if ident in restricted_details else pictures[ident][2],
                            "baseModel": "Community sample",
                            "meta": {"prompt": f"Community artwork {ident}"},
                            "reactions": ["Heart"]
                            if ident == 100
                            else ["Laugh"]
                            if ident == 104
                            else [],
                            "stats": {
                                "heartCountAllTime": 18 if ident == 100 else 0,
                                "laughCountAllTime": 5 if ident == 104 else 0,
                            },
                        }
                    ).json()
                    for ident in ids_in_batch
                ],
            )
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
                            "createdAt": "2025-11-18T03:00:00Z"
                            if ident == 104
                            else "2025-11-19T03:00:00Z",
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
    seen = SeenStore(tmp_path / "views.sqlite")
    mirror = ContentMirror(tmp_path, SocialGateway(lambda: (OWNER, PROVIDER), transport))
    decoration = CardMetadata(
        mirror.gateway, FollowerCounts(tmp_path / "followers.sqlite"), lambda: action_clock[0]
    )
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
            actions=GalleryActions(
                ActionWire(lambda: (OWNER, credentials()[1]), httpx.MockTransport(action_provider)),
                lambda: action_clock[0],
            ),
            content=mirror,
            card_metadata=decoration,
            artwork_details=ArtworkDetailService(mirror.gateway),
            seen=seen,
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
            fixture_social=True,
            fixture_collection_grants=lambda: (True, True),
            fixture_user_grant=lambda: True,
            module_factory=registry,
            media=MediaRelay(transport, lambda: media_clock[0]),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
        )
        errors: list[str] = []
        hidden_media_requests: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "request",
            lambda request: (
                hidden_media_requests.append(request.url)
                if "/api/app-media?" in request.url and "artwork=101" in request.url
                else None
            ),
        )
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
        rendered = page.locator(
            '[data-sdk-component="artwork-card"][data-presentation="artwork"]', has=card
        )
        expect(rendered).to_be_visible()
        expect(rendered.locator("time")).to_have_attribute("datetime", "2025-11-19")
        expect(rendered.get_by_text("777 followers", exact=True)).to_be_visible()
        size_marker = rendered.locator(".artist-emerging")
        expect(size_marker).to_be_visible()
        expect(size_marker).to_have_attribute("title", "Fewer than 1,000 followers")
        avatar = rendered.locator(".artist-initial img")
        expect(avatar).to_be_visible()
        avatar.evaluate("(img) => img.decode()")
        assert avatars == [AVATAR] and decorated == [("Aster", "Juniper")]
        expect(rendered.get_by_label("Hearts: 18, reacted", exact=True)).to_be_visible()
        assert reaction_batches == [(100, 103)]
        reaction_route = (
            f"{app.url}/api/app-gallery-actions?app_id=community&community=true&artwork=100"
        )
        follow_route = reaction_route + "&follow_control=true"
        primary_follow = rendered.get_by_role("button", name="Follow Aster", exact=True)
        expect(primary_follow).to_have_attribute("aria-pressed", "false")
        initial_actions = list(account_reactions.calls)
        assert initial_actions == ["user.getFollowingUsers"]
        refused = page.request.put(
            reaction_route,
            headers={"Origin": app.url},
            data={"kind": "follow", "desired": True},
        )
        assert refused.status == 409 and account_reactions.calls == initial_actions
        wrong_scope = page.request.put(
            follow_route,
            headers={"Origin": app.url},
            data={"kind": "reaction", "reaction": "Heart", "desired": False},
        )
        assert wrong_scope.status == 404 and account_reactions.calls == initial_actions
        rendered.get_by_role("button", name="Hearts: 18, reacted", exact=True).click()
        expect(rendered.get_by_role("button", name="Hearts: 22", exact=True)).to_have_attribute(
            "aria-pressed", "false"
        )
        assert account_reactions.writes == ["reaction.toggle"]
        assert account_reactions.calls[len(initial_actions) :] == [
            "reaction.getMyImageReactions",
            "reaction.toggle",
            "reaction.getMyImageReactions",
            "image.get",
        ]
        page.screenshot(path=artifact / f"direct-reaction-{width}.png")
        if width == 768:
            account_reactions.interrupt = True
            rendered.get_by_role("button", name="Hearts: 22", exact=True).click()
            reload_reactions = rendered.get_by_role("button", name="Reload reaction state")
            expect(reload_reactions).to_be_visible()
            assert account_reactions.writes == ["reaction.toggle"] * 2
            account_reactions.interrupt = False
            reload_reactions.click()
            expect(
                rendered.get_by_role("button", name="Hearts: 22, reacted", exact=True)
            ).to_have_attribute("aria-pressed", "true")
            assert account_reactions.writes == ["reaction.toggle"] * 2
        before_follow = len(account_reactions.calls)
        primary_follow.click()
        expect(rendered.get_by_role("button", name="Unfollow Aster", exact=True)).to_have_attribute(
            "aria-pressed", "true"
        )
        assert account_reactions.calls[before_follow:] == [
            "user.getFollowingUsers",
            "user.toggleFollow",
            "user.getFollowingUsers",
        ]
        assert (
            rendered.evaluate("""(card) => {
            const at = (select) => card.querySelector(select).getBoundingClientRect();
            return at('.artist-identity').top - at('.artist-kind').bottom;
        }""")
            >= 6
        )
        page.screenshot(path=artifact / f"confirmed-follow-{width}.png")
        if width == 768:
            action_clock[0] += 61
            account_reactions.following_unavailable = True
            mutations = list(account_reactions.writes)
            with page.expect_response(
                lambda response: "/api/app-gallery-decorations?" in response.url
            ) as response:
                page.get_by_role("button", name="Refresh recommendations").click()
            assert response.value.ok
            assert "follow" not in response.value.json()["cards"]["100"]
            expect(rendered.get_by_text("777 followers", exact=True)).to_be_visible()
            expect(rendered.get_by_label("Hearts: 18, reacted", exact=True)).to_be_visible()
            expect(rendered.locator(".artist-follow")).to_be_hidden()
            assert account_reactions.calls[-1] == "user.getFollowingUsers"
            assert account_reactions.writes == mutations
            page.screenshot(path=artifact / "follow-state-unavailable-768.png")
            action_clock[0] += 61
            account_reactions.following_unavailable = False
            page.get_by_role("button", name="Refresh recommendations").click()
            expect(
                rendered.get_by_role("button", name="Unfollow Aster", exact=True)
            ).to_be_visible()
        other = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by Juniper")
        )
        expect(other.get_by_label("Hearts: 0", exact=True)).to_be_visible()
        page.screenshot(path=artifact / f"creator-decoration-{width}.png")
        if width != 390:
            other.evaluate("(card) => card.scrollIntoView({block:'center'})")
            expect(other.locator(".artist-preview img")).to_have_attribute("data-loaded", "true")
            assert VIDEO not in touched_videos
            page.emulate_media(reduced_motion="no-preference")
            other.locator(".artist-preview video").evaluate(
                """(player) => player.currentTime > 0 || new Promise((resolve, reject) => {
                    const timer = setTimeout(() => reject(new Error("No inline playback")), 4000);
                    player.addEventListener("timeupdate", () => { clearTimeout(timer); resolve(true); }, {once:true});
                })"""
            )
            assert VIDEO in touched_videos
            page.screenshot(path=artifact / f"inline-video-{width}.png")
            clearance = other.evaluate("""(card) => {
                const playback = card.querySelector(".artist-play").getBoundingClientRect();
                const person = card.querySelector(".artist-identity").getBoundingClientRect();
                const menu = card.querySelector(".artist-menu summary").getBoundingClientRect();
                return {vertical: person.top - playback.bottom, horizontal: menu.left - playback.right};
            }""")
            assert clearance["vertical"] >= 0 and clearance["horizontal"] >= 0
        more = page.get_by_label("More actions for Aster")
        more.click()
        page.get_by_role("button", name="Add image to collection").click()
        picker = page.get_by_role("dialog", name="Add image to collection")
        expect(page.locator(".artist-preview video")).to_have_count(0)
        page.emulate_media(reduced_motion="reduce")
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
        expect(dialog.get_by_text("Community artwork 100", exact=True)).to_be_visible()
        expect(dialog.get_by_text("illustration", exact=True)).to_be_visible()
        dialog.get_by_label("Report reason").select_option("ownership")
        dialog.get_by_role("button", name="Send report").click()
        expect(dialog.get_by_text("Report recorded.")).to_be_visible()
        page.screenshot(path=artifact / f"report-{width}.png")
        page.keyboard.press("Escape")
        expect(card).to_be_focused()
        if width != 390:
            group_next_page = True
            action_clock[0] += 61
            media_clock[0] += 11
            card.evaluate("node => node.setAttribute('data-retained-card', 'true')")
            page.get_by_role("button", name="Load more recommendations").click()
            expect(page.get_by_text("More recommendations loaded.", exact=False)).to_be_visible()
            expect(card).to_have_attribute("data-retained-card", "true")
            expect(card).to_have_count(1)
            grouped = page.locator(".artist-card", has=card)
            expect(grouped).to_have_attribute("data-presentation", "creator")
            expect(grouped.get_by_text("1 of 2 · image", exact=True)).to_be_visible()
            expect(
                grouped.get_by_text("Recommended by Synthetic Member", exact=False)
            ).to_be_visible()
            expect(page.get_by_text("Repeated credit", exact=False)).to_have_count(0)
            expect(page.get_by_role("button", name="Open artwork by Second Page")).to_be_visible()
            group_url = f"{app.url}/api/app-community?app_id=community&append=true&cursor=19"
            assert page.request.get(group_url).json()["state"] == "expired"
            carousel_url = (
                f"{app.url}/api/app-community-artwork?app_id=community&artwork=101&step=older"
            )
            assert page.request.get(carousel_url).status == 404
            group_link = grouped.get_by_role("link", name="Open on Civitai", exact=False)
            grouped.get_by_role("button", name="Browse older artwork").click()
            expect(group_link).to_have_attribute("href", "https://civitai.com/images/104")
            expect(grouped.locator("time")).to_have_attribute("datetime", "2025-11-18")
            expect(grouped.get_by_text("Recommended by Second Member", exact=False)).to_be_visible()
            byline = grouped.locator(".artist-identity").bounding_box()
            assert byline is not None
            for label in ("Browse newer artwork", "Browse older artwork"):
                arrow = grouped.get_by_role("button", name=label).bounding_box()
                assert arrow is not None and arrow["y"] + arrow["height"] < byline["y"]
            changed = list(account_reactions.writes)
            grouped.get_by_role("button", name="Laughs: 5, reacted", exact=True).click()
            expect(grouped.get_by_text("Reaction confirmed.", exact=False)).to_be_visible()
            assert grouped_reactions.writes == ["reaction.toggle"]
            assert account_reactions.writes == changed
            page.screenshot(path=artifact / f"grouped-carousel-{width}.png")

            grouped.get_by_role("button", name="Artwork details").click()
            expect(dialog.get_by_text("Community artwork 104", exact=True)).to_be_visible()
            expect(dialog.get_by_text("Recommended by Second Member", exact=False)).to_be_visible()
            dialog.get_by_label("Report reason").select_option("abuse")
            dialog.get_by_role("button", name="Send report").click()
            expect(dialog.get_by_text("Report recorded.")).to_be_visible()
            assert ("report", {"artwork": 104, "reason": "abuse"}) in operations
            page.screenshot(path=artifact / f"grouped-detail-{width}.png")
            dialog.get_by_role("button", name="Newer artwork").press("ArrowLeft")
            expect(dialog.get_by_text("Community artwork 100", exact=True)).to_be_visible()
            expect(
                dialog.get_by_text("Recommended by Synthetic Member", exact=False)
            ).to_be_visible()

            pending: list[Route] = []
            pattern = "**/api/app-community-artwork?*"
            page.route(pattern, lambda route: pending.append(route))
            dialog.get_by_role("button", name="Older artwork").click()
            expect(dialog.get_by_text("Checking artwork…", exact=True)).to_be_visible()
            assert len(pending) == 1
            page.keyboard.press("Escape")
            expect(card).to_be_focused()
            delayed = pending.pop()
            delayed.fulfill(response=delayed.fetch())
            page.unroute(pattern)
            expect(group_link).to_have_attribute("href", "https://civitai.com/images/100")
            grouped_media_missing = True
            media_clock[0] += 11
            grouped.get_by_role("button", name="Browse older artwork").click()
            expect(grouped.get_by_text("1 of 1 · image", exact=True)).to_be_visible()
            expect(group_link).to_have_attribute("href", "https://civitai.com/images/100")
            expect(grouped.get_by_role("button", name="Browse older artwork")).to_be_hidden()
            assert seen.artwork(OWNER, [100, 104]) == set()
            group_next_page = False
            action_clock[0] += 61
            media_clock[0] += 11
            page.get_by_role("button", name="Refresh recommendations").click()
            expect(card).to_be_visible()
            expect(grouped.get_by_role("button", name="Browse older artwork")).to_be_hidden()
        page.get_by_role("button", name="Next recommendations").click()
        second = page.get_by_role("button", name="Open artwork by Second Page")
        expect(second).to_be_visible()
        before_old_reaction = list(account_reactions.calls)
        assert page.request.get(reaction_route).status == 404
        assert page.request.get(follow_route).status == 404
        assert account_reactions.calls == before_old_reaction
        retired_video = page.request.get(
            f"{app.url}/api/app-media?app_id=community&community=true&artwork=103&poster=true"
        )
        assert retired_video.status == 404
        expect(second.get_by_text("0 followers", exact=True)).to_be_visible()
        expect(second.locator(".artist-initial img")).to_have_count(0)
        expect(second.locator(".artist-initial")).to_have_text("S")
        retired_avatar = page.request.get(
            f"{app.url}/api/app-gallery-avatar",
            params={"app_id": "community", "community": "true", "artwork": "100"},
        )
        assert retired_avatar.status == 204
        retired_activity = page.request.get(
            f"{app.url}/api/app-gallery-decorations",
            params={"app_id": "community", "community": "true", "artwork": "100"},
        )
        assert retired_activity.ok and retired_activity.json() == {"cards": {}}
        expired = page.request.get(
            f"{app.url}/api/app-artwork-collections",
            params={"app_id": "community", "surface": "community", "artwork": "100"},
        )
        assert expired.status == 404
        page.get_by_label("Media on this page").select_option("video")
        expect(page.get_by_text("No recommendations match", exact=False)).to_be_visible()
        before_hidden = list(media)
        page.get_by_label("Civitai artwork URL or ID").fill("https://civitai.com/images/101")
        page.get_by_role("button", name="Review recommendation").click()
        expect(dialog.get_by_text("its preview is hidden", exact=False)).to_be_visible()
        expect(dialog.locator("img,video")).to_have_count(0)
        assert not any(action == "recommend" for action, _ in operations)
        assert media == before_hidden and not hidden_media_requests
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
        expect(other).to_be_visible()
        assert hide_writes == [
            {
                "kind": "user",
                "data": [{"id": 21, "username": "Aster"}],
                "hidden": True,
            }
        ]
        restricted_details.add(103)
        other.get_by_role("button", name="Artwork details").click()
        expect(
            dialog.get_by_text("outside your current content controls", exact=False)
        ).to_be_visible()
        expect(dialog.get_by_role("button", name="Close", exact=True)).to_be_focused()
        expect(dialog.locator("video, img, a")).to_have_count(0)
        expect(dialog.get_by_label("Report reason")).to_have_count(0)
        expect(other).to_have_count(0)
        assert (
            page.request.get(
                f"{app.url}/api/app-media?app_id=community&community=true&artwork=103"
            ).status
            == 404
        )
        page.screenshot(path=artifact / f"detail-filtered-{width}.png")
        page.keyboard.press("Escape")
        filter_choice = page.get_by_label("Media on this page")
        expect(filter_choice).to_be_focused()
        expect(page.get_by_text("No eligible recommendations remain on this page.")).to_be_visible()
        filter_choice.select_option("video")
        expect(other).to_have_count(0)
        expect(page.get_by_role("button", name="Next recommendations")).to_be_visible()
        assert not errors
        browser.close()
