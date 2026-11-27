import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope

CREATOR = 451


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_my_profile_imports_independently_and_analyzes_activity(
    tmp_path: Path,
    width: int,
    height: int,
) -> None:
    following: set[int] = {452}
    changed: list[int] = []
    fail_confirmation = False

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal fail_confirmation
        action = request.url.path.rsplit("/", 1)[-1]
        assert request.url.host == "civitai.red" and "cookie" not in request.headers
        if request.method == "POST":
            assert action == "user.toggleFollow"
            ident = json.loads(request.content)["json"]["targetUserId"]
            assert ident == CREATOR
            following.symmetric_difference_update({ident})
            changed.append(ident)
            fail_confirmation = len(changed) == 2
            return envelope(None)
        if action == "user.getFollowingUsers":
            if fail_confirmation:
                fail_confirmation = False
                return httpx.Response(503)
            return envelope(sorted(following))
        assert action == "image.getInfinite" and request.method == "GET"
        query = json.loads(request.url.params["input"])["json"]
        if "reactions" in query:
            return envelope(
                {
                    "items": [
                        {
                            "id": index,
                            "user": {"id": CREATOR, "username": "Aster"},
                            "tags": [{"name": "Luminous"}],
                            "reactions": [
                                {"reaction": "Heart" if index < 9 else "Like", "userId": OWNER}
                            ],
                        }
                        for index in range(1, 13)
                    ],
                    "nextCursor": None,
                }
            )
        if "userId" in query:
            assert query["userId"] == OWNER
            return envelope(
                {
                    "items": [
                        {
                            "id": index,
                            "user": {"id": OWNER},
                            "tags": [{"name": "Luminous"}],
                            "modelVersionIds": [555],
                        }
                        for index in range(25, 28)
                    ],
                    "nextCursor": None,
                }
            )
        return envelope(
            {
                "items": [
                    {"id": index, "tags": [{"name": "Luminous" if index == 72 else "Other"}]}
                    for index in range(72, 78)
                ],
                "nextCursor": None,
            }
        )

    transport = httpx.MockTransport(upstream)
    wire = SocialGateway(credentials, transport)
    snapshots = SocialSnapshots(tmp_path / "social.json", wire)
    features = ProfileFeatures(wire)
    actions = GalleryActions(ActionWire(credentials, transport))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("app.json", Path("modules/my-profile/app.json").read_bytes())
    prebuilt = buffer.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=snapshots,
            profile_features=features,
            actions=actions,
        )

    with (
        snapshots.running(),
        features.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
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
            {"name": "my-profile.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        expect(
            page.get_by_text("Import your activity to see your reactions", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Import Civitai activity").click()
        expect(page.get_by_role("heading", name="Worth Following")).to_be_visible()
        expect(page.get_by_role("heading", name="Reaction mix")).to_be_visible()
        expect(page.get_by_text("Heart", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Follow Aster", exact=True)).to_be_visible()
        assert not changed
        page.get_by_role("button", name="Analyze recent work and tags").click()
        expect(page.get_by_text("Version 555", exact=False)).to_be_visible()
        expect(page.get_by_role("heading", name="Distinctive reactions")).to_be_visible()
        expect(
            page.get_by_role("heading", name="Recent reactions · 12 sampled works")
        ).to_be_visible()
        expect(page.get_by_text("luminous · 12 works · 100% of tagged sample")).to_be_visible()
        expect(page.get_by_text("6.0× baseline", exact=False)).to_have_count(0)
        expect(page.get_by_text("6× baseline", exact=False)).to_be_visible()
        page.get_by_role("button", name="Follow Aster", exact=True).click()
        expect(page.get_by_role("button", name="Unfollow Aster", exact=True)).to_be_visible()
        assert changed == [CREATOR]
        expect(page.locator(".profile-metrics dd")).to_have_text(["12", "2", "1", "0"])
        follow_write = page.get_by_role("button", name="Unfollow Aster", exact=True)
        with page.expect_request(
            lambda r: "/api/app-profile?" in r.url and r.method == "PUT"
        ) as hit:
            follow_write.press("Enter")
        endpoint = hit.value.url
        check = page.get_by_role("button", name="Check follow status for Aster")
        expect(check).to_be_focused()
        expect(page.get_by_text("Could not confirm follow status", exact=False)).to_be_visible()
        assert changed == [CREATOR, CREATOR]
        assert page.request.get(f"{endpoint}&follow_creator=452").status == 404
        with page.expect_request(f"{endpoint}&follow_creator={CREATOR}") as recovery:
            check.press("Enter")
        assert recovery.value.method == "GET"
        expect(page.get_by_role("button", name="Follow Aster", exact=True)).to_be_focused()
        expect(page.locator(".profile-metrics dd")).to_have_text(["12", "1", "1", "1"])
        assert changed == [CREATOR, CREATOR]
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        artifacts = Path("artifacts/p7/my-profile")
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=artifacts / f"profile-{width}.png", full_page=True)
        browser.close()
