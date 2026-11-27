import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.follower_counts import FollowerCounts
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import STALE_AFTER, SocialSnapshot, SocialSnapshots
from gallery_fixture import gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_dashboard_renders_exact_saved_activity_and_an_empty_verified_result(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    now = int(time.time())
    calls: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "user.getFollowingUsers":
            return envelope([72, 90])
        assert method == "image.getInfinite"
        return envelope({"items": [], "nextCursor": None})

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    path = tmp_path / "activity.json"
    snap = SocialSnapshot(
        owner=OWNER,
        generation="f" * 32,
        completed=now - STALE_AFTER - 5,
        followed=frozenset({72}),
        reacted=frozenset({71, 72}),
        names=frozenset({"aster ink", "birch"}),
        works=29,
        creator_names={71: "Aster Ink", 72: "Birch", 73: "Pine"},
        activity_creator_counts={71: 10, 72: 8, 73: 11},
        reaction_counts={71: 10, 72: 8},
        reactions={"Heart": 13, "Like": 5, "Dislike": 11},
    )
    path.write_text(snap.model_dump_json(), encoding="utf-8")
    social = SocialSnapshots(path, wire)
    features = ProfileFeatures(wire)
    counts = FollowerCounts(tmp_path / "followers.sqlite", lambda: now)
    counts.record(OWNER, [(71, "Aster Ink", 839)], now - 5)
    counts.record(OWNER, [(72, "Birch", 962)], now - 86405)
    counts.record(OWNER + 1, [(73, "Pine", 1)], now - 5)
    gallery = ArchiveGallery(gallery_fixture(tmp_path))

    manifest = tmp_path / "modules" / "my-profile" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/my-profile/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=social,
            profile_features=features,
            recommendations=Recommendations(gallery, wire, counts),
        )

    with (
        social.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="dark" if theme == "dark" else "light",
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        expect(page.get_by_text("Saved activity may be out of date.")).to_be_visible()
        stamp = page.locator("time")
        expect(stamp).to_have_count(1)
        assert stamp.evaluate("(el) => Date.parse(el.dateTime)") == snap.completed * 1000
        expect(page.locator(".profile-metrics dd")).to_have_text(["29", "1", "3", "1"])
        distribution = page.locator(".reaction-mix")
        expect(distribution.locator("strong")).to_have_text("29")
        expect(distribution.locator("li")).to_have_text(
            [
                "Like · 5 · 17.2%",
                "Heart · 13 · 44.9%",
                "Laugh · 0 · 0%",
                "Cry · 0 · 0%",
                "Dislike · 11 · 37.9%",
            ]
        )
        expect(distribution.locator(".reaction-mix-ring circle")).to_have_count(4)
        top = page.locator(".profile-panel").filter(
            has=page.get_by_role("heading", name="Top creators")
        )
        expect(top.get_by_role("link", name="@Aster Ink")).to_have_attribute(
            "href", "https://civitai.red/user/Aster%20Ink"
        )
        expect(top.get_by_text("839 followers", exact=False)).to_be_visible()
        expect(top.get_by_text("962 followers (last known)", exact=False)).to_be_visible()
        expect(top.get_by_text("11 works", exact=True)).to_be_visible()
        expect(top.get_by_text("Emerging", exact=True)).to_have_count(1)
        expect(top.get_by_text("Following", exact=True)).to_have_count(1)
        assert "1 follower" not in top.inner_text()
        assert not calls
        shots = Path("artifacts/foundation/profile-dashboard")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"stale-{theme}-{width}.png", full_page=True)
        page.get_by_role("button", name="Delete local discovery data").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="Delete local discovery data").click()
        expect(page.get_by_text("Local discovery data deleted.")).to_be_visible()
        expect(distribution).to_have_count(0)
        page.get_by_role("button", name="Import Civitai activity").click()
        expect(page.get_by_text("No reacted works were found.", exact=False)).to_be_visible()
        expect(page.locator(".profile-metrics dd")).to_have_text(["0", "2", "0", "0"])
        expect(
            distribution.get_by_text("There are no reactions in the saved activity.")
        ).to_be_visible()
        assert calls == ["user.getFollowingUsers", "image.getInfinite"] and not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=shots / f"empty-{theme}-{width}.png", full_page=True)
        browser.close()
