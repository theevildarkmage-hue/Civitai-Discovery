import json
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.card_metadata import CardMetadata
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import STALE_AFTER, SocialSnapshot, SocialSnapshots
from gallery_fixture import DAY
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_distinct_reaction_thresholds_and_confirmed_follow_share_owner_state(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    creators = {
        "OftenReacted": (501, 10),
        "JustBelowBar": (502, 9),
        "AlreadyFollowed": (503, 12),
        "BelowHeart": (504, 4),
        "HeartAtFive": (505, 5),
    }
    followed = {503}
    writes: list[int] = []
    clock = [1_700_000_000.0]
    viewer = [OWNER]

    def upstream(request: httpx.Request) -> httpx.Response:
        op = request.url.path.rsplit("/", 1)[-1]
        assert request.url.host == "civitai.red"
        if request.method == "POST":
            assert op == "user.toggleFollow"
            ident = json.loads(request.content)["json"]["targetUserId"]
            assert ident == 501
            writes.append(ident)
            followed.symmetric_difference_update({ident})
            return envelope(None)
        if op == "user.getFollowingUsers":
            return envelope(sorted(followed))
        if op == "reaction.getMyImageReactions":
            return envelope({})
        calls = op.split(",")
        inputs = json.loads(request.url.params["input"])
        rows = []
        for index, name in enumerate(calls):
            values = inputs[str(index)]["json"]
            if name == "user.getCreator":
                alias = values["username"]
                rows.append(envelope({"id": creators[alias][0], "username": alias}).json())
            else:
                assert name == "image.get"
                artwork = values["id"]
                creator = list(creators.values())[(artwork - 9800) % 5][0]
                rows.append(
                    envelope({"id": artwork, "user": {"id": creator}, "reactions": []}).json()
                )
        return httpx.Response(200, json=rows)

    transport = httpx.MockTransport(upstream)
    gateway = SocialGateway(credentials, transport)
    social = SocialSnapshots(tmp_path / "social.json", gateway, lambda: clock[0])
    social.current = SocialSnapshot(
        owner=OWNER,
        generation="c" * 32,
        completed=int(clock[0]),
        followed=frozenset(followed),
        reacted=frozenset(ident for ident, _ in creators.values()),
        names=frozenset(name.casefold() for name in creators),
        works=sum(count for _, count in creators.values()),
        creator_names={ident: name for name, (ident, _) in creators.items()},
        reactions={"Like": 40, "Heart": 20},
        reaction_counts={ident: count for ident, count in creators.values()},
    )
    archive = Archive(tmp_path / "archive.sqlite")
    window = Window.on(DAY, "morning")
    archive.queue((window,), ratings=(1, 2))
    with archive.write() as db:
        db.execute("UPDATE feeds SET status='complete'")
        db.executemany(
            UPSERT,
            [
                Artwork(
                    9800 + serial,
                    window.start_ms + 10_000 - serial,
                    name,
                    creator,
                    media_type="image",
                    rating=1,
                    availability="available",
                    reactions=20 - serial,
                ).columns("familiarity-fixture", 1)
                for serial, (name, (creator, _)) in enumerate(creators.items())
            ],
        )
        db.execute(
            UPSERT,
            Artwork(
                9805,
                window.start_ms + 100,
                "OftenReacted",
                501,
                media_type="image",
                rating=1,
                availability="available",
                reactions=0,
            ).columns("familiarity-fixture", 1),
        )
    for name in ("daily-gallery", "my-profile"):
        manifest = tmp_path / f"modules/{name}/app.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(Path(f"modules/{name}/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            social=social,
            profile_features=ProfileFeatures(gateway),
            actions=GalleryActions(ActionWire(credentials, transport)),
            card_metadata=CardMetadata(gateway, FollowerCounts(tmp_path / "followers.sqlite")),
        )

    output = Path("artifacts/foundation/familiarity")
    output.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: viewer[0],
            fixture_social=True,
            module_factory=registry,
        ) as app,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        nav = page.get_by_role("navigation", name="Workspace")
        nav.get_by_role("button", name="App Manager").click()
        for name in ("Daily Gallery", "My Profile"):
            page.get_by_role("button", name=f"Enable {name}").click()

        daily = nav.get_by_role("button", name="Daily Gallery", exact=True)
        profile = nav.get_by_role("button", name="My Profile", exact=True)
        profile.click()
        worth = page.get_by_role("heading", name="Worth Following").locator("..")
        expect(worth.get_by_role("link", name="@OftenReacted", exact=True)).to_be_visible()
        expect(worth.get_by_role("link", name="@JustBelowBar", exact=True)).to_have_count(0)
        expect(worth.get_by_role("link", name="@AlreadyFollowed", exact=True)).to_have_count(0)
        page.screenshot(path=output / f"profile-{theme}-{width}.png")

        daily.click()
        rows = page.locator("[data-sdk-component='artwork-card']")
        expect(rows).to_have_count(5)
        for name, (_, count) in creators.items():
            stage = page.get_by_role("button", name=f"Open artwork by {name}", exact=True)
            indicator = stage.locator(".artist-familiarity")
            if count >= 5 and name != "AlreadyFollowed":
                expect(indicator).to_be_visible()
                expect(stage).to_have_accessible_description(re.compile(rf"reacted to {count} of"))
            else:
                expect(indicator).to_be_hidden()
        often = rows.filter(has=page.get_by_role("button", name="Open artwork by OftenReacted"))
        expect(often.get_by_text("followers", exact=False)).to_have_count(0)
        next_art = often.get_by_role("button", name="Browse older artwork")
        next_art.click()
        expect(often.get_by_role("link", name="Open on Civitai", exact=False)).to_have_attribute(
            "href", "https://civitai.com/images/9805"
        )
        expect(often.locator(".artist-familiarity")).to_be_visible()
        page.screenshot(path=output / f"gallery-{theme}-{width}.png")

        often.get_by_role("button", name="Follow OftenReacted", exact=True).click()
        expect(
            often.get_by_role("button", name="Unfollow OftenReacted", exact=True)
        ).to_be_visible()
        expect(often.locator(".artist-familiarity")).to_be_hidden()
        assert writes == [501]
        profile.click()
        expect(worth.get_by_role("link", name="@OftenReacted", exact=True)).to_have_count(0)
        expect(page.get_by_text("No new creators meet that threshold yet.")).to_be_visible()

        daily.click()
        expect(
            often.get_by_role("button", name="Unfollow OftenReacted", exact=True)
        ).to_be_visible()
        clock[0] += STALE_AFTER
        page.reload()
        expect(rows).to_have_count(5)
        expect(page.locator(".artist-familiarity:visible")).to_have_count(0)
        clock[0] -= STALE_AFTER
        viewer[0] = OWNER + 1
        page.reload()
        expect(rows).to_have_count(5)
        expect(page.locator(".artist-familiarity:visible")).to_have_count(0)
        assert not errors and writes == [501]
        browser.close()
