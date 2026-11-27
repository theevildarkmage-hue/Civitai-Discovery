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
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.artist_hiding import ArtistHiding
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.artwork_facts import ArtworkDetailService
from discovery_core.card_metadata import CardMetadata
from discovery_core.civitai_gateway import ENDPOINT, ListingGateway
from discovery_core.content_mirror import ContentMirror
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from discovery_core.time_machine import TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import CDN, DAY, gallery_fixture, sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER, credentials, envelope

VIDEO_URL = "https://image.civitai.com/fixture/oldest.webm"
IMAGE_URL = "https://image.civitai.com/fixture/oldest.png"
RATED_URL = "https://image.civitai.com/fixture/rating-sample.png"


def work(ident: int, actor: int, name: str, rating: int = 1) -> dict[str, object]:
    return {
        "id": ident,
        "userId": actor,
        "username": name,
        "browsingLevel": rating,
        "type": "video" if ident == 2 else "image",
        "createdAt": f"2024-11-03T05:00:00.00{ident}Z"
        if ident in (1, 2)
        else f"2025-01-{ident:02}T00:00:00Z",
        "url": VIDEO_URL if ident == 2 else RATED_URL if ident == 3 else IMAGE_URL,
        "stats": {},
    }


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
@pytest.mark.parametrize("confirmed_missing", [False, True])
def test_time_machine_primes_independently_and_reloads_progress(
    tmp_path: Path,
    width: int,
    height: int,
    confirmed_missing: bool,
) -> None:
    hits: list[tuple[int, str | None]] = []
    name_reads: list[str] = []
    reaction_reads: list[tuple[int, ...]] = []
    missing_reads: list[str] = []
    relayed: list[str] = []
    media_clock = [1.0]
    collection_writes: list[object] = []
    hide_writes: list[object] = []
    hidden_artist = False
    restricted_details: set[int] = set()
    menus = width != 390 and not confirmed_missing
    account_reactions = ActionProvider(creator=451, artwork=1)
    account_reactions.reactions.add("Heart")
    account_reactions.following = True
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal hidden_artist
        action = request.url.path
        if action.endswith("collection.getAllUser"):
            return envelope([{"id": 88, "name": "History favorites", "userId": OWNER}])
        if action.endswith("collection.saveItem"):
            collection_writes.append(json.loads(request.content)["json"])
            return envelope({"status": "added"})
        if action.endswith("hiddenPreferences.getHidden"):
            return envelope(
                {
                    "hiddenUsers": [{"id": 451, "username": "Aster"}] if hidden_artist else [],
                    "blockedUsers": [],
                    "blockedByUsers": [],
                    "hiddenTags": [],
                    "hiddenImages": [],
                }
            )
        if action.endswith("hiddenPreferences.toggleHidden"):
            hide_writes.append(json.loads(request.content)["json"])
            hidden_artist = True
            return envelope({"success": True})
        if action.endswith("tag.getVotableTags"):
            return httpx.Response(200, json=[envelope([{"id": 72, "name": "Landscape"}]).json()])
        if action.endswith("user.getFollowingUsers"):
            return envelope([451, 452])
        if action.endswith("image.getInfinite"):
            return envelope({"items": [], "nextCursor": None})
        if "user.getCreator" in action:
            params = json.loads(request.url.params["input"])
            by_id = {451: "Aster", 452: "Birch"}
            by_name = {name: actor for actor, name in by_id.items()}
            if "username" in params["0"]["json"]:
                names = [item["json"]["username"] for item in params.values()]
                name_reads.extend(names)
                result = [
                    envelope(
                        {
                            "id": by_name[name],
                            "username": name,
                            "profilePicture": {"url": CDN if confirmed_missing else IMAGE_URL},
                            "stats": {"followerCountAllTime": 777 if name == "Aster" else 0},
                        }
                        if name in by_name
                        else None
                    ).json()
                    for name in names
                ]
                return httpx.Response(200, json=result)
            return httpx.Response(
                200,
                json=[
                    {"result": {"data": {"json": {"id": actor, "username": by_id[actor]}}}}
                    for item in params.values()
                    if (actor := item["json"]["id"])
                ],
            )
        if "image.get" in action:
            params = json.loads(request.url.params["input"])
            artworks = tuple(row["json"]["id"] for row in params.values())
            reaction_reads.append(artworks)
            return httpx.Response(
                200,
                json=[
                    envelope(
                        {
                            "id": ident,
                            "user": {
                                "id": 452 if ident == 6 else 451,
                                "username": "Birch" if ident == 6 else "Aster",
                            },
                            "availability": "Public",
                            "ingestion": "Scanned",
                            "nsfwLevel": 16 if ident in restricted_details else 1,
                            "baseModel": "Historical sample",
                            "meta": {"prompt": f"Historic artwork {ident}"},
                            "reactions": sorted(account_reactions.reactions) if ident == 1 else [],
                            "stats": {"heartCountAllTime": 16 if ident == 1 else 0},
                        }
                    ).json()
                    for ident in artworks
                ],
            )
        assert str(request.url).startswith(ENDPOINT + "?") and request.method == "GET"
        assert request.url.params["sort"] == "Oldest"
        ident = int(request.url.params["userId"])
        cursor = request.url.params.get("cursor")
        hits.append((ident, cursor))
        if ident == 452:
            birch = work(6, 452, "Birch")
            if confirmed_missing:
                birch["url"] = IMAGE_URL.replace("oldest", "birch")
            return httpx.Response(200, json={"items": [birch], "metadata": {}})
        if cursor:
            return httpx.Response(200, json={"items": [work(4, 451, "Aster")], "metadata": {}})
        return httpx.Response(
            200,
            json={
                "items": [work(1, 451, "Aster"), work(2, 451, "Aster"), work(3, 451, "Aster", 16)],
                "metadata": {"nextCursor": "advance"},
            },
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        relayed.append(str(request.url))
        if str(request.url) == VIDEO_URL:
            return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
        if confirmed_missing and str(request.url) in (
            IMAGE_URL,
            IMAGE_URL.replace("oldest", "birch"),
        ):
            missing_reads.append(str(request.url))
            return httpx.Response(410)
        assert str(request.url) in (IMAGE_URL, CDN, RATED_URL)
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    relay = httpx.MockTransport(upstream)
    wire = SocialGateway(credentials, relay)
    personal = SocialSnapshots(tmp_path / "signals.json", wire)
    history = TimeMachineJobs(
        TimeMachine(tmp_path / "history.sqlite"),
        wire,
        ListingGateway(credentials, engine=relay),
    )
    shared_views = SeenStore(tmp_path / "viewed.sqlite")
    counts = FollowerCounts(tmp_path / "counts.sqlite")
    archive = gallery_fixture(tmp_path)
    mirror = ContentMirror(tmp_path, wire)
    with archive.write() as db:
        db.execute(
            "UPDATE metadata SET creator='Aster',creator_id=451,thumbnail=? WHERE id=1",
            (IMAGE_URL,),
        )
        db.execute(
            "UPDATE metadata SET creator='Aster',creator_id=451,media_type='video',thumbnail=? WHERE id=2",
            (VIDEO_URL,),
        )
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr("app.json", Path("modules/time-machine/app.json").read_bytes())
    prebuilt = payload.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            social=personal,
            time_machine=history,
            actions=GalleryActions(ActionWire(credentials, httpx.MockTransport(account_reactions)))
            if menus
            else None,
            seen=shared_views,
            card_metadata=CardMetadata(wire, counts),
            content=mirror if menus else None,
            artist_hiding=ArtistHiding(mirror, lambda _: credentials(), relay) if menus else None,
            artwork_details=ArtworkDetailService(wire) if menus else None,
            collections=ArtworkCollections(lambda *_: credentials(), relay) if menus else None,
        )

    with (
        history.lifecycle(),
        personal.running(),
        mirror.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            fixture_user_grant=lambda: menus,
            fixture_collection_grants=lambda: (menus, menus),
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(media), lambda: time.monotonic() + media_clock[0]),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            color_scheme="dark" if width == 1440 else "light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "time-machine.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Time Machine").click()
        target = Path("artifacts/p7/time-machine")
        target.mkdir(parents=True, exist_ok=True)
        if width != 390 and not confirmed_missing:
            daily = io.BytesIO()
            with zipfile.ZipFile(daily, "w") as container:
                container.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
            gallery_package = daily.getvalue()
            page.get_by_label("Or choose a .cadapp file").set_input_files(
                {
                    "name": "daily-gallery.cadapp",
                    "mimeType": "application/zip",
                    "buffer": gallery_package,
                }
            )
            page.get_by_label("Package SHA-256").fill(hashlib.sha256(gallery_package).hexdigest())
            page.get_by_role("button", name="Install or update package").click()
            page.get_by_role("button", name="Enable Daily Gallery").click()
            result = page.request.put(
                f"{app.url}/api/app-gallery-seen?app_id=daily-gallery&day={DAY.isoformat()}",
                headers={**app.headers, "Origin": app.url},
                data={"artworks": [1]},
            )
            assert result.ok and result.json()["viewed"] == [1]
            page.get_by_role("button", name="Open Daily Gallery").click()
            gallery_artist = page.locator(
                '[data-sdk-component="artwork-card"][data-presentation="creator"]',
                has=page.get_by_role("button", name="Open artwork by Aster"),
            )
            expect(page.get_by_role("button", name="Load more artists")).to_be_visible()
            expect(gallery_artist).to_have_count(0)
            page.get_by_role("button", name="Load more artists").click()
            gallery_artist.get_by_role("button", name="Show artwork 2 of 2").click()
            expect(
                gallery_artist.get_by_role("link", name="Open on Civitai", exact=False)
            ).to_have_attribute("href", "https://civitai.com/images/1")
            gallery_artist.locator(".artist-preview img").evaluate("(img) => img.decode()")
            expect(gallery_artist.get_by_text("777 followers", exact=True)).to_be_visible()
            expect(gallery_artist.get_by_text("Seen", exact=True)).to_be_visible()
            page.screenshot(path=target / f"shared-id-daily-{width}.png")
            page.get_by_role("navigation").get_by_role(
                "button", name="Time Machine", exact=True
            ).click()
        else:
            page.get_by_role("button", name="Open Time Machine").click()
        page.get_by_role("button", name="Import Civitai activity").click()
        expect(page.get_by_text("0 of 2 creators prepared.", exact=False)).to_be_visible()
        assert not hits
        page.get_by_role("button", name="Prepare history").click()
        expect(page.get_by_text("2 of 2 creators prepared.", exact=False)).to_be_visible()
        assert hits == [(451, None), (452, None)]
        aster = page.get_by_role("button", name="Open oldest unseen work by Aster")
        birch = page.get_by_role("button", name="Open oldest unseen work by Birch")
        expect(aster).to_be_visible()
        shared_card = page.locator(
            '[data-sdk-component="artwork-card"][data-presentation="artwork"]', has=aster
        )
        if confirmed_missing:
            if width == 390:
                page.evaluate(
                    "window.scrollTo({top: document.body.scrollHeight, behavior: 'instant'})"
                )
            expect(birch).to_have_count(0)
            play = shared_card.get_by_role("button", name="Play video on card")
            expect(play).to_be_visible()
            assert play.evaluate(
                """button => button.getBoundingClientRect().top >
                    button.parentElement.getBoundingClientRect().top"""
            )
            expect(shared_card.get_by_text("777 followers", exact=True)).to_be_visible()
            assert sorted(missing_reads) == sorted(
                [IMAGE_URL, IMAGE_URL.replace("oldest", "birch")]
            )
            assert shared_views.artwork(OWNER, [1, 2, 6]) == set()
            with history.store.connect() as db:
                assert [
                    tuple(row)
                    for row in db.execute("SELECT creator,position FROM progress ORDER BY creator")
                ] == [(451, 0), (452, 0)]
            capture = Path("artifacts/foundation/unavailable-artwork")
            capture.mkdir(parents=True, exist_ok=True)
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
            page.screenshot(path=capture / f"history-walk-{width}.png")
            if width == 1440:
                # Normal motion plays the current authorized chronological video through
                # the same lane as Daily Gallery. Release it on a motion-preference change.
                shared_card.evaluate("(card) => card.scrollIntoView({block:'center'})")
                page.emulate_media(reduced_motion="no-preference")
                shared_card.locator(".artist-preview video").evaluate(
                    """(player) => player.currentTime > 0 || new Promise((resolve, reject) => {
                        const timer = setTimeout(() => reject(new Error("No inline playback")), 4000);
                        player.addEventListener("timeupdate", () => { clearTimeout(timer); resolve(true); }, {once:true});
                    })"""
                )
                page.screenshot(path=capture / "history-inline-video-1440.png")
                page.emulate_media(reduced_motion="reduce")
                expect(page.locator(".artist-preview video")).to_have_count(0)
            page.get_by_label("Find a followed creator").fill("ast")
            page.get_by_role("option", name="Aster", exact=False).click()
            expect(page.get_by_role("button", name="Open artwork 1 by Aster")).to_have_count(0)
            expect(page.get_by_text("0 of 1 known works seen.", exact=False)).to_be_visible()
            page.get_by_role("button", name="Open artwork 2 by Aster").click()
            detail = page.get_by_role("dialog")
            expect(detail.get_by_text("Collection record 2", exact=False)).to_be_visible()
            detail.locator("video").evaluate("(video) => video.play()")
            page.wait_for_function(
                "document.querySelector('#app-detail-media video')?.currentTime > 0"
            )
            page.screenshot(path=capture / f"history-detail-{width}.png")
            detail.get_by_role("button", name="Mark as seen").click()
            expect(detail).to_be_hidden()
            assert shared_views.artwork(OWNER, [1, 2, 6]) == {2}
            assert not errors
            browser.close()
            return
        expect(birch).to_be_visible()
        expect(shared_card).to_have_count(1)
        expect(shared_card.get_by_text("777 followers", exact=True)).to_be_visible()
        expect(page.get_by_text("0 followers", exact=True)).to_be_visible()
        avatar = shared_card.locator(".artist-initial img")
        shared_card.locator(".artist-initial").scroll_into_view_if_needed()
        expect(avatar).to_be_visible()
        avatar.evaluate("img => img.decode()")
        expect(shared_card.get_by_label("Hearts: 16, reacted", exact=True)).to_be_visible()
        assert (1, 6) in reaction_reads
        assert name_reads.count("Aster") == 1
        hidden = page.request.get(
            f"{app.url}/api/app-gallery-decorations",
            params={"app_id": "time-machine", "history": "true", "artwork": "3"},
        )
        assert hidden.ok and hidden.json() == {"cards": {}}
        invalid = page.request.get(
            f"{app.url}/api/app-gallery-decorations",
            params={
                "app_id": "time-machine",
                "history": "true",
                "day": DAY.isoformat(),
                "artwork": "1",
            },
        )
        assert invalid.status == 404
        if menus:
            scoped = f"{app.url}/api/app-gallery-actions?app_id=time-machine&history=true"
            expect(
                shared_card.get_by_role("button", name="Unfollow Aster", exact=True)
            ).to_have_attribute("aria-pressed", "true")
            preflight = list(account_reactions.calls)
            assert page.request.get(f"{scoped}&artwork=3").status == 404
            assert account_reactions.calls == preflight
            shared_card.get_by_role("button", name="Hearts: 16, reacted", exact=True).click()
            expect(
                shared_card.get_by_role("button", name="Hearts: 22", exact=True)
            ).to_have_attribute("aria-pressed", "false")
            assert account_reactions.writes == ["reaction.toggle"]
            page.screenshot(path=target / f"direct-reaction-{width}.png")
            following = shared_card.get_by_role("button", name="Unfollow Aster", exact=True)
            following.press("Enter")
            unfollowed = shared_card.get_by_role("button", name="Follow Aster", exact=True)
            expect(unfollowed).to_be_focused()
            expect(unfollowed).to_have_attribute("aria-pressed", "false")
            assert account_reactions.writes == ["reaction.toggle", "user.toggleFollow"]
            unfollowed.click()
            expect(following).to_have_attribute("aria-pressed", "true")
            assert account_reactions.writes == [
                "reaction.toggle",
                "user.toggleFollow",
                "user.toggleFollow",
            ]
            page.screenshot(path=target / f"confirmed-follow-{width}.png")
        if width != 390:
            shared_card.locator(".artist-preview img").evaluate("(img) => img.decode()")
            expect(aster).to_have_accessible_name("Open oldest unseen work by Aster, seen")
            expect(shared_card.locator(".artist-preview")).to_have_css("opacity", "0.45")
            page.screenshot(path=target / f"shared-id-history-{width}.png")
            viewed = page.get_by_label("Previously viewed artwork")
            viewed.select_option("hide")
            expect(shared_card).to_be_hidden()
            expect(birch).to_be_visible()
            page.screenshot(path=target / f"viewed-hidden-{width}.png")
            viewed.select_option("show")
            expect(shared_card).to_be_visible()
        page.screenshot(path=target / f"walk-{width}.png", full_page=True)
        aster.click()
        modal = page.get_by_role("dialog")
        expect(modal.get_by_text("Collection record 1", exact=False)).to_be_visible()
        modal.get_by_role("button", name="Mark as seen").click()
        expect(modal).not_to_be_visible()
        assert shared_views.artwork(OWNER, [1, 2, 3]) == {1}
        assert shared_views.creators(OWNER + 1, ["Aster"]) == set()
        aster.click()
        expect(modal.get_by_text("Collection record 2", exact=False)).to_be_visible()
        if menus:
            expect(modal.get_by_text("Historic artwork 2", exact=True)).to_be_visible()
            expect(modal.get_by_text("Historical sample", exact=True)).to_be_visible()
        player = modal.locator("video")
        player.evaluate("(video) => video.play()")
        page.wait_for_function("document.querySelector('#app-detail-media video')?.currentTime > 0")
        page.screenshot(path=target / f"video-{width}.png")
        page.keyboard.press("Escape")
        page.reload()
        expect(
            page.get_by_role("navigation").get_by_role("button", name="Time Machine", exact=True)
        ).to_have_attribute("aria-current", "page")
        aster.click()
        expect(modal.get_by_text("Collection record 2", exact=False)).to_be_visible()
        assert hits == [(451, None), (452, None)]
        page.keyboard.press("Escape")
        find = page.get_by_label("Find a followed creator")
        find.fill("R")
        options = page.get_by_role("listbox").get_by_role("option")
        expect(options).to_have_text(["Aster1 of 2 so far seen", "Birch0 of 1 seen"])
        find.press("ArrowUp")
        expect(options.nth(1)).to_have_attribute("aria-selected", "true")
        find.press("ArrowDown")
        expect(options.first).to_have_attribute("aria-selected", "true")
        find.press("Escape")
        expect(find).to_have_attribute("aria-expanded", "false")
        expect(find).to_be_focused()
        find.fill("AST_")
        expect(page.get_by_text("No followed creator matches", exact=False)).to_be_visible()
        find.fill("aSt")
        expect(options.first).to_contain_text("1 of 2 so far seen")
        find.press("ArrowDown")
        page.screenshot(path=target / f"creator-suggestions-{width}.png")
        find.press("Enter")
        expect(page.get_by_text("1 of 2 known works seen.", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork 2 by Aster")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork 3 by Aster")).to_have_count(0)
        assert hits == [(451, None), (452, None)]
        page.get_by_role("button", name="Load more creator work").click()
        expect(page.get_by_role("button", name="Open artwork 4 by Aster")).to_be_visible()
        expect(
            page.get_by_role("button", name="Open artwork 2 by Aster").locator("time")
        ).to_have_attribute("datetime", "2024-11-03")
        expect(
            page.get_by_role("button", name="Open artwork 4 by Aster").locator("time")
        ).to_have_attribute("datetime", "2025-01-04")
        assert hits == [(451, None), (452, None), (451, "advance")]
        page.screenshot(path=target / f"creator-{width}.png", full_page=True)
        if width != 390:

            def settings() -> None:
                page.get_by_role("button", name="Account menu").click()
                page.get_by_role("button", name="Settings", exact=True).click()

            history_tab = page.get_by_role("navigation").get_by_role("button", name="Time Machine")
            daily_tab = page.get_by_role("navigation").get_by_role("button", name="Daily Gallery")
            daily_tab.click()
            gallery_filters = page.get_by_role("button", name="Filters", exact=False)
            gallery_filters.click()
            daily_media = page.get_by_label("Media type")
            daily_media.select_option("video")
            history_tab.click()
            expect(daily_media).to_have_count(0)
            expect(page.get_by_label("Generation model")).to_have_count(0)
            expect(page.get_by_role("button", name="Open artwork 4 by Aster")).to_be_visible()
            settings()
            coverage = page.get_by_role("checkbox", name="XXX", exact=True)
            coverage.check()
            with page.expect_response(
                lambda response: response.request.method == "PUT"
            ) as saved_settings:
                page.get_by_role("button", name="Save settings").click()
            assert (
                saved_settings.value.ok
                and "XXX" in saved_settings.value.json()["values"]["preview_ratings"]
            )
            media_clock[0] += 11
            history_tab.click()
            mature = page.get_by_role("button", name="Open artwork 3 by Aster")
            expect(mature).to_be_visible()
            mature.locator(".artist-preview img").evaluate("(img) => img.decode()")
            assert RATED_URL in relayed
            expect(page.get_by_role("button", name="Back to the Time Machine walk")).to_be_visible()
            old_history = page.request.get(
                f"{app.url}/api/app-history?app_id=time-machine&creator=451",
            ).json()
            assert [row["id"] for row in old_history["cards"]] == [2, 3, 4]
            held: list[Route] = []
            intercept = True

            def slow_history(route: Route) -> None:
                if intercept and "creator=451" in route.request.url:
                    held.append(route)
                else:
                    route.continue_()

            history_route = "**/api/app-history?*"
            page.route(history_route, slow_history)
            with page.expect_request(lambda req: "creator=451" in req.url and "offset=" in req.url):
                history_tab.click()
            settings()
            coverage.uncheck()
            assert len(held) == 1
            with page.expect_response(
                lambda response: response.request.method == "PUT"
            ) as saved_settings:
                page.get_by_role("button", name="Save settings").click()
            assert (
                saved_settings.value.ok
                and "XXX" not in saved_settings.value.json()["values"]["preview_ratings"]
            )
            intercept = False
            media_clock[0] += 11
            mature_reads = relayed.count(RATED_URL)
            history_tab.click()
            healthy_card = page.get_by_role("button", name="Open artwork 4 by Aster")
            expect(healthy_card).to_be_visible()
            healthy_card.locator(".artist-preview img").evaluate("(img) => img.decode()")
            assert len(held) == 1
            held.pop().fulfill(json=old_history)
            page.unroute(history_route)
            expect(mature).to_have_count(0)
            expect(page.get_by_role("button", name="Open artwork 2 by Aster")).to_be_visible()
            assert (
                page.request.get(
                    f"{app.url}/api/app-media?app_id=time-machine&history=true&artwork=3&cover=true"
                ).status
                == 404
            )
            daily_copy = page.request.get(
                f"{app.url}/api/app-media?app_id=daily-gallery&day={DAY.isoformat()}&artwork=3&cover=true"
            )
            assert daily_copy.ok and daily_copy.body() == sample_image()
            assert relayed.count(RATED_URL) == mature_reads
            assert hits == [(451, None), (452, None), (451, "advance")]
            assert 3 not in shared_views.artwork(OWNER, [2, 3, 4])
            page.screenshot(path=target / f"creator-filter-reentry-{width}.png")
            daily_tab.click()
            gallery_filters.click()
            expect(daily_media).to_have_value("video")
            daily_media.select_option("all")
            history_tab.click()
            expect(page.get_by_role("button", name="Open artwork 4 by Aster")).to_be_visible()
        if menus:
            blocked = page.request.get(
                f"{app.url}/api/app-artwork-collections",
                params={"app_id": "time-machine", "surface": "history", "artwork": "3"},
            )
            assert (
                blocked.status == 404
            )  # Owner follows Aster, but artwork 3 is outside current policy.
            accessible = page.locator(
                ".artist-card", has=page.get_by_role("button", name="Open artwork 2 by Aster")
            )
            accessible.get_by_label("More actions for Aster").click()
            accessible.get_by_role("button", name="Add image to collection").click()
            saved = page.get_by_role("dialog", name="Add image to collection")
            saved.get_by_role("button", name="History favorites").click()
            expect(saved.get_by_role("status")).to_have_text("Added to History favorites.")
            assert collection_writes == [
                {
                    "type": "Image",
                    "imageId": 2,
                    "collections": [{"collectionId": 88, "userId": OWNER}],
                    "removeFromCollectionIds": [],
                }
            ]
            page.screenshot(path=target / f"collection-{width}.png")
            page.keyboard.press("Escape")
        page.get_by_role("button", name="Back to the Time Machine walk").click()
        expect(aster).to_be_visible()
        if menus:
            shared_card.get_by_label("More actions for Aster").click()
            shared_card.get_by_role("button", name="Hide this artist").click()
            hiding = page.get_by_role("dialog", name="Hide this artist")
            page.screenshot(path=target / f"hide-artist-{width}.png")
            hiding.get_by_role("button", name="Hide artist on Civitai").click()
            expect(aster).to_have_count(0)
            expect(birch).to_be_visible()
            assert hide_writes == [
                {
                    "kind": "user",
                    "data": [{"id": 451, "username": "Aster"}],
                    "hidden": True,
                }
            ]
            with history.store.connect() as db:
                before = db.execute(
                    "SELECT position,advanced FROM progress WHERE owner=? AND creator=452", (OWNER,)
                ).fetchone()
            assert before is not None
            seen_before = shared_views.artwork(OWNER, [6])
            restricted_details.add(6)
            birch.click()
            expect(
                modal.get_by_text("outside your current content controls", exact=False)
            ).to_be_visible()
            expect(modal.get_by_role("button", name="Mark as seen")).to_have_count(0)
            expect(modal.locator("video, img, a")).to_have_count(0)
            expect(birch).to_have_count(0)
            assert (
                page.request.get(
                    f"{app.url}/api/app-media?app_id=time-machine&history=true&artwork=6"
                ).status
                == 404
            )
            page.screenshot(path=target / f"detail-filtered-{width}.png")
            page.keyboard.press("Escape")
            expect(
                page.get_by_text("An artwork no longer matches your content controls.")
            ).to_be_focused()
            assert shared_views.artwork(OWNER, [6]) == seen_before
            with history.store.connect() as db:
                after = db.execute(
                    "SELECT position,advanced FROM progress WHERE owner=? AND creator=452", (OWNER,)
                ).fetchone()
            assert after == before
            page.get_by_role("navigation").get_by_role(
                "button", name="Daily Gallery", exact=True
            ).click()
            expect(page.get_by_text("Artists 1–12.", exact=False)).to_be_visible()
            expect(page.get_by_role("button", name="Open artwork by Aster")).to_have_count(0)
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        assert not errors
        browser.close()
