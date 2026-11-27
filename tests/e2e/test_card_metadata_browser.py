"""Real shell hydration with owned provider, CDN, and permission fixtures."""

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
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.card_metadata import CardMetadata
from discovery_core.follower_counts import CREATOR_TTL, FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import CDN, DAY, gallery_fixture, sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER, credentials, envelope

AVATAR = "https://image.civitai.com/fixture/avatar.png"


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_gallery_hydrates_scoped_profiles_and_grouped_reactions(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    actions = ActionProvider()
    batches: list[tuple[str, list[object]]] = []
    reads: list[str] = []
    now = [1.0]
    unavailable = [False]
    active_owner = [OWNER]
    hold_group = Event()
    group_entered = Event()
    release_group = Event()

    def read_credentials() -> tuple[int, str]:
        return active_owner[0], f"synthetic-reading-{active_owner[0]}"

    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL WHERE media_type='video'")
        db.execute("UPDATE metadata SET creator_id=? WHERE id IN (1,2)", (actions.creator,))

    def upstream(request: httpx.Request) -> httpx.Response:
        if str(request.url) in (AVATAR, CDN):
            assert "authorization" not in request.headers and "cookie" not in request.headers
            if str(request.url) == AVATAR:
                reads.append("avatar")
            return httpx.Response(
                200, content=sample_image(), headers={"content-type": "image/png"}
            )
        assert request.url.host == "civitai.red"
        owner = active_owner[0]
        assert request.headers["authorization"] == "Bearer " + read_credentials()[1]
        assert request.method == "GET" and request.url.params["batch"] == "1"
        method = request.url.path.split("/")[-1].split(",")[0]
        items = [v["json"] for v in json.loads(request.url.params["input"]).values()]
        batches.append((method, items))
        if method == "user.getCreator":
            if unavailable[0]:
                return httpx.Response(503)
            data = [
                {
                    "id": actions.creator,
                    "username": "dailytotal",
                    "profilePicture": {"url": AVATAR},
                    "stats": {"followerCountAllTime": 1234 if owner == OWNER else 41},
                }
                if fields["username"] == "DailyTotal"
                else {"id": 123, "username": "Wrong Artist"}
                for fields in items
            ]
        else:
            assert method == "image.get"
            if hold_group.is_set():
                group_entered.set()
                assert release_group.wait(3)
            data = [
                {
                    "id": fields["id"],
                    "reactions": (["Heart"] if owner == OWNER else ["Laugh"])
                    if fields["id"] == 2
                    else [],
                    "stats": {"heartCountAllTime": 16, "laughCountAllTime": 7}
                    if owner != OWNER
                    else {"heartCountAllTime": 16},
                }
                for fields in items
            ]
        return httpx.Response(200, json=[envelope(row).json() for row in data])

    wire = httpx.MockTransport(upstream)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            actions=GalleryActions(
                ActionWire(credentials, httpx.MockTransport(actions)), lambda: now[0]
            ),
            collections=ArtworkCollections(lambda *_: read_credentials(), wire),
            card_metadata=CardMetadata(
                SocialGateway(read_credentials, wire),
                FollowerCounts(tmp_path / "counts.sqlite", lambda: now[0]),
                lambda: now[0],
            ),
        )

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as zipped:
        zipped.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    content = package.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: active_owner[0],
            fixture_social=True,
            module_factory=registry,
            media=MediaRelay(wire, clock=lambda: now[0]),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="dark" if width == 1440 else "light",
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        params = {"app_id": "daily-gallery", "day": DAY.isoformat(), "artwork": "2"}
        assert (
            httpx.get(
                app.url + "/api/app-gallery-avatar", params=params, trust_env=False
            ).status_code
            == 401
        )
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": content}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(content).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        card = page.locator(
            ".artist-card", has=page.get_by_role("button", name="Open artwork by DailyTotal")
        )
        expect(card.get_by_text("1,234 followers")).to_be_visible()
        menu_bounds = card.get_by_label("More actions for DailyTotal").bounding_box()
        account_bounds = card.get_by_role("button", name="Follow or react").bounding_box()
        assert menu_bounds is not None and account_bounds is not None
        assert account_bounds["y"] >= menu_bounds["y"] + menu_bounds["height"]
        expect(card.locator(".reaction-active")).to_have_attribute(
            "aria-label", "Hearts: 16, reacted"
        )
        expect(card.get_by_role("button", name="Follow DailyTotal", exact=True)).to_have_attribute(
            "aria-pressed", "false"
        )
        avatar = card.locator(".artist-initial img")
        expect(avatar).to_have_attribute("src", re.compile(r"^/api/app-gallery-avatar\?"))
        avatar.evaluate("img => img.decode()")
        card.locator(".artist-preview img").evaluate("img => img.decode()")
        assert reads == ["avatar"]
        assert not actions.writes
        assert [name for name, _ in batches] == ["user.getCreator", "image.get"]
        assert all(len(group) == 12 for _, group in batches)
        deny = page.request.get(
            app.url + "/api/app-gallery-decorations", params={**params, "artwork": "7"}
        )
        assert deny.ok and deny.json() == {"cards": {}}
        deny_image = page.request.get(
            app.url + "/api/app-gallery-avatar", params={**params, "media_filter": "video"}
        )
        assert deny_image.status == 204
        assert reads == ["avatar"]

        shots = Path("artifacts/foundation/card-metadata")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"first-paint-{width}.png")
        waiting: list[Route] = []
        pattern = "**/api/app-gallery-decorations?*"
        page.route(pattern, lambda route: waiting.append(route))
        page.reload()
        expect(card).to_be_visible()
        card.get_by_role("button", name="Follow or react").click()
        heart = card.get_by_role("button", name="Heart", exact=True)
        expect(heart).to_have_attribute("aria-pressed", "false")
        like = card.get_by_role("button", name="Like", exact=True)
        like.click()
        expect(like).to_have_attribute("aria-pressed", "true")
        assert len(waiting) == 1
        direct_like = card.get_by_role("button", name="Likes: 8, reacted", exact=True)
        expect(direct_like).to_have_attribute("aria-pressed", "true")
        direct_like.click()
        expect(card.get_by_role("button", name="Likes: 7", exact=True)).to_have_attribute(
            "aria-pressed", "false"
        )
        expect(card.get_by_text("Total 42", exact=True)).to_be_visible()
        route = waiting.pop()
        route.fulfill(response=route.fetch())
        expect(card.get_by_text("1,234 followers")).to_be_visible()
        expect(card.get_by_role("button", name="Hearts: 22", exact=True)).to_have_attribute(
            "aria-pressed", "false"
        )
        expect(card.locator(".reaction-active")).to_have_count(0)
        page.screenshot(path=shots / f"direct-reaction-{width}.png")
        actions.interrupt = True
        card.get_by_role("button", name="Likes: 7", exact=True).click()
        expect(card.get_by_text("Could not confirm the reaction.", exact=False)).to_be_visible()
        expect(card.get_by_role("button", name="Likes: 7", exact=True)).to_be_disabled()
        assert actions.writes == ["reaction.toggle"] * 3
        actions.interrupt = False
        reload = card.get_by_role("button", name="Reload reaction state")
        expect(reload).to_be_focused()
        page.keyboard.press("Enter")
        expect(card.get_by_role("button", name="Likes: 8, reacted", exact=True)).to_have_attribute(
            "aria-pressed", "true"
        )
        assert actions.writes == ["reaction.toggle"] * 3
        with page.expect_request(re.compile(r"/api/app-gallery-decorations\?.*artwork=1$")):
            card.get_by_role("button", name="Browse older artwork").click()
        expect(card.get_by_text("2 of 2", exact=False)).to_be_visible()
        expect(card.locator(".reaction-active")).to_have_count(0)
        assert len(waiting) == 1
        route = waiting.pop()
        route.fulfill(response=route.fetch())
        expect(card.get_by_label("Hearts: 16", exact=True)).to_be_visible()
        assert actions.writes == ["reaction.toggle"] * 3
        page.unroute(pattern)
        unavailable[0] = True
        now[0] += CREATOR_TTL
        page.reload()
        expect(card.get_by_text("1,234 followers (cached)", exact=True)).to_be_visible()
        expect(card.get_by_label("Hearts: 16, reacted", exact=True)).to_be_visible()
        avatar.evaluate("img => img.decode()")
        page.screenshot(path=shots / f"stale-followers-{width}.png")
        attempted = sum(method == "user.getCreator" for method, _ in batches)
        page.reload()
        expect(card.get_by_text("1,234 followers (cached)", exact=True)).to_be_visible()
        assert sum(method == "user.getCreator" for method, _ in batches) == attempted
        assert actions.writes == ["reaction.toggle"] * 3
        follow_read = re.compile(r"/api/app-gallery-decorations\?.*artwork=1$")
        held_follow: list[Route] = []
        page.route(follow_read, lambda route: held_follow.append(route))
        with page.expect_request(follow_read):
            card.get_by_role("button", name="Browse older artwork").click()
        expect(card.get_by_text("2 of 2", exact=False)).to_be_visible()
        assert len(held_follow) == 1
        old_follow = held_follow.pop()
        before_follow = old_follow.fetch()
        card.get_by_role("button", name="Follow DailyTotal", exact=True).click()
        following = card.get_by_role("button", name="Unfollow DailyTotal", exact=True)
        expect(following).to_have_attribute("aria-pressed", "true")
        old_follow.fulfill(response=before_follow)
        expect(following).to_have_attribute("aria-pressed", "true")
        page.unroute(follow_read)
        page.screenshot(path=shots / f"confirmed-follow-{width}.png")
        actions.interrupt = True
        following.click()
        check_follow = card.get_by_role("button", name="Check follow status for DailyTotal")
        expect(check_follow).to_be_visible()
        assert actions.writes == ["reaction.toggle"] * 3 + ["user.toggleFollow"] * 2
        actions.interrupt = False
        check_follow.click()
        expect(card.get_by_role("button", name="Follow DailyTotal", exact=True)).to_have_attribute(
            "aria-pressed", "false"
        )
        assert actions.writes == ["reaction.toggle"] * 3 + ["user.toggleFollow"] * 2
        actions.following_unavailable = True
        now[0] += 61
        page.reload()
        expect(card.get_by_label("Hearts: 16, reacted", exact=True)).to_be_visible()
        expect(card.get_by_role("button", name="Follow DailyTotal", exact=True)).to_have_count(0)
        assert actions.writes == ["reaction.toggle"] * 3 + ["user.toggleFollow"] * 2
        actions.following_unavailable = False
        # Simulate the old browser session being replaced while the provider
        # has already admitted its grouped response. The real core route must
        # revalidate the browser session before returning that earlier result.
        unavailable[0] = False
        now[0] += CREATOR_TTL
        hold_group.set()
        try:
            with page.expect_response(
                lambda answer: "/api/app-gallery-decorations?" in answer.url
            ) as pending:
                page.reload()
                assert group_entered.wait(3)
                active_owner[0] = OWNER + 1
                release_group.set()
            assert pending.value.status == 404
        finally:
            hold_group.clear()
            release_group.set()
        expect(card.locator(".reaction-active")).to_have_count(0)
        expect(card.get_by_text("1,234 followers", exact=False)).to_have_count(0)
        page.reload()
        expect(card.get_by_text("41 followers", exact=True)).to_be_visible()
        expect(card.get_by_label("Laughs: 7, reacted", exact=True)).to_be_visible()
        expect(card.get_by_label("Hearts: 16, reacted", exact=True)).to_have_count(0)
        page.screenshot(path=shots / f"owner-transition-{width}.png")
        assert not errors
        browser.close()
