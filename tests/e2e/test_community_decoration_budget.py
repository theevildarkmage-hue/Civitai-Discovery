import json
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from action_fixture import ActionProvider
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.card_metadata import CardMetadata
from discovery_core.community import Community
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import credentials, envelope

AVATAR = "https://image.civitai.com/fixture/creator-1.png"


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_late_creator_decoration_and_cover_do_not_block_explicit_follow(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    upstream = Feed()
    upstream.rows[None] = ([row(i) for i in range(1, 9)], None)
    community = Community(upstream, Metadata())
    actions = ActionProvider(creator=101, artwork=1)
    decoration_started, finish_decoration = Event(), Event()
    profiles: list[tuple[str, ...]] = []

    def decoration(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.method == "GET"
        assert request.headers["authorization"] == "Bearer fixture-community-decoration"
        assert "cookie" not in request.headers and request.url.params["batch"] == "1"
        method = request.url.path.rsplit("/", 1)[-1].split(",")[0]
        fields = [record["json"] for record in json.loads(request.url.params["input"]).values()]
        if method == "user.getCreator":
            names = tuple(item["username"] for item in fields)
            profiles.append(names)
            if "Creator 1" in names:
                decoration_started.set()
                assert finish_decoration.wait(6), "Fixture creator read was not released"
            results = [
                {
                    "id": 100 + int(name.split()[-1]),
                    "username": name,
                    "stats": {"followerCountAllTime": 321},
                    **({"profilePicture": {"url": AVATAR}} if name == "Creator 1" else {}),
                }
                for name in names
            ]
        else:
            assert method == "image.get"
            results = [
                {"id": item["id"], "reactions": [], "stats": {"heartCountAllTime": 12}}
                for item in fields
            ]
        return httpx.Response(200, json=[envelope(item).json() for item in results])

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            community=community,
            actions=GalleryActions(
                ActionWire(lambda: (7, credentials()[1]), httpx.MockTransport(actions))
            ),
            card_metadata=CardMetadata(
                SocialGateway(
                    lambda: (7, "fixture-community-decoration"), httpx.MockTransport(decoration)
                ),
                FollowerCounts(tmp_path / "followers.sqlite"),
            ),
        )

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            fixture_social=True,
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
            service_workers="block",
        )
        errors: list[str] = []
        cover_requests: list[int] = []
        held_covers: list[Route] = []
        page.on("pageerror", lambda error: errors.append(error.message))

        def gate_cover(route: Route) -> None:
            fields = parse_qs(urlsplit(route.request.url).query)
            if fields.get("cover") == ["true"]:
                cover_requests.append(int(fields["artwork"][0]))
                if len(cover_requests) == 2:
                    held_covers.append(route)
                    return
            route.continue_()

        page.route("**/api/app-media?*", gate_cover)
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        first = page.locator(
            ".community-cards .artist-card",
            has=page.get_by_role("button", name="Open artwork by Creator 1"),
        )
        shots = Path("artifacts/foundation/community-decoration-budget")
        shots.mkdir(parents=True, exist_ok=True)
        try:
            first.locator(".artist-preview img[data-loaded=true]").evaluate(
                "image => image.decode()"
            )
            assert decoration_started.wait(2)
            expect(first.get_by_text("321 followers", exact=True)).to_have_count(0)
            check = first.get_by_role(
                "button", name="Check follow status for Creator 1", exact=True
            )
            expect(check).to_be_enabled(timeout=2500)
            check.click(timeout=2500)
            assert actions.writes == []
            follow = first.get_by_role("button", name="Follow Creator 1", exact=True)
            expect(follow).to_be_enabled(timeout=2500)
            follow.click(timeout=2500)
            expect(
                first.get_by_role("button", name="Unfollow Creator 1", exact=True)
            ).to_have_attribute("aria-pressed", "true", timeout=2500)
            assert actions.writes == ["user.toggleFollow"]
            assert not finish_decoration.is_set()
            assert len(held_covers) == 1 and len(cover_requests) == 2
            assert cover_requests[0] == 1 and cover_requests[1] != 1
            page.screenshot(path=shots / f"follow-while-deferred-{width}.png")
        finally:
            finish_decoration.set()
            for route in held_covers:
                route.continue_()
        expect(first.get_by_text("321 followers", exact=True)).to_be_visible()
        first.locator(".artist-initial img[data-loaded=true]").evaluate("image => image.decode()")
        expect(
            first.get_by_role("button", name="Unfollow Creator 1", exact=True)
        ).to_have_attribute("aria-pressed", "true")
        assert upstream.calls == [None] and actions.writes == ["user.toggleFollow"]
        assert 1 <= len(profiles) <= 2 and all(1 <= len(group) <= 4 for group in profiles)
        assert not errors
        page.screenshot(path=shots / f"decoration-loaded-{width}.png")
        browser.close()
