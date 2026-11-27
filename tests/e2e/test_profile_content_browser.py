from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.content_mirror import ContentMirror
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_profile_imports_content_controls_and_keeps_policy_during_outage(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    viewer = [OWNER]
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET creator_id=500 WHERE id=4")
    calls: list[str] = []
    empty: dict[str, object] = {
        "__v": 2,
        "hiddenUsers": [],
        "blockedUsers": [],
        "blockedByUsers": [],
        "hiddenImages": [],
        "hiddenImagesImplicit": [],
        "hiddenTags": [],
    }
    active = {
        **empty,
        "hiddenUsers": [{"id": 500, "username": "NewestTie"}],
        "hiddenImages": [5],
        "hiddenTags": [],
    }
    held = Event()
    finish_refresh = Event()

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        assert request.url.path.endswith(".getHidden")
        assert "cookie" not in request.headers
        calls.append(request.method)
        if len(calls) == 1:
            return envelope(empty)
        if len(calls) == 2:
            held.set()
            assert finish_refresh.wait(8)
            return envelope(active)
        assert len(calls) == 3
        raise httpx.ReadTimeout("synthetic service outage", request=request)

    wire = SocialGateway(lambda: (viewer[0], credentials()[1]), httpx.MockTransport(provider))
    mirror = ContentMirror(tmp_path, wire)
    for app_id in ("my-profile", "daily-gallery"):
        manifest = tmp_path / "modules" / app_id / "app.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(Path(f"modules/{app_id}/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            gallery=ArchiveGallery(archive),
            content=mirror,
            social=SocialSnapshots(tmp_path / "activity.json", wire),
            profile_features=ProfileFeatures(wire),
        )

    with (
        mirror.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: viewer[0],
            module_factory=registry,
            content=mirror,
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="light" if theme == "light" else "dark",
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.context.route(
            "https://civitai.red/user/account",
            lambda route: route.fulfill(
                content_type="text/html",
                body="<title>Synthetic account control destination</title>",
            ),
        )
        page.goto(app.url)
        nav = page.get_by_role("navigation")
        nav.get_by_role("button", name="App Manager").click()
        for name in ("My Profile", "Daily Gallery"):
            page.get_by_role("button", name=f"Enable {name}").click()
        page.get_by_role("button", name="Open My Profile").click()
        panel = page.get_by_role("region", name="Civitai content controls")
        expect(
            panel.get_by_text("once your account preferences are read", exact=False)
        ).to_be_visible()
        assert not calls
        manage = panel.get_by_role("link", name="Manage on Civitai")
        expect(manage).to_have_attribute("rel", "noopener noreferrer")
        with page.expect_popup() as opened:
            manage.click()
        popup = opened.value
        expect(popup).to_have_title("Synthetic account control destination")
        assert (
            popup.url == "https://civitai.red/user/account"
            and popup.evaluate("window.opener") is None
        )
        popup.close()
        shots = Path("artifacts/foundation/profile-content")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / f"never-{theme}-{width}.png")
        panel.get_by_role("button", name="Import Civitai content controls").click()
        expect(panel.get_by_text("Nothing is hidden", exact=False)).to_be_visible()
        assert calls == ["GET"]
        daily = nav.get_by_role("button", name="Daily Gallery", exact=True)
        profile = nav.get_by_role("button", name="My Profile", exact=True)
        daily.click()
        newest = page.get_by_role("button", name="Open artwork by NewestTie")
        expect(newest).to_be_visible()
        profile.click()
        refresh = panel.get_by_role("button", name="Refresh Civitai content controls")
        expect(refresh).to_be_enabled(timeout=7500)
        refresh.click()
        try:
            assert held.wait(4)
            expect(panel.get_by_text("Reading Civitai preferences.", exact=False)).to_be_visible()
            daily.click()
            expect(newest).to_be_visible()
        finally:
            finish_refresh.set()
        expect(newest).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by DailyTotal")).to_be_visible()
        profile.click()
        status = panel.get_by_role("status")
        expect(status).to_contain_text(
            "1 hidden or blocked creator, 0 hidden tags, 1 hidden artwork."
        )
        page.screenshot(path=shots / f"current-{theme}-{width}.png")
        expect(refresh).to_be_enabled(timeout=7500)
        refresh.click()
        expect(status).to_contain_text("Refresh failed. Using the saved controls.")
        expect(status).to_contain_text("1 hidden artwork.")
        expect(refresh).to_be_disabled()
        page.screenshot(path=shots / f"retained-{theme}-{width}.png")
        daily.click()
        expect(newest).to_have_count(0)
        assert (
            page.request.get(
                f"{app.url}/api/app-gallery-artwork?app_id=daily-gallery&day={DAY}&artwork=4"
            ).status
            == 404
        )
        viewer[0] += 1
        page.reload()
        profile.click()
        expect(status).to_contain_text("No current controls are available for this account")
        expect(status).not_to_contain_text("1 hidden artwork")
        assert calls == ["GET", "GET", "GET"]
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        browser.close()
