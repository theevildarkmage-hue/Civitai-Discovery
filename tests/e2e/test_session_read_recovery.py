import json
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlencode

import httpx
import pytest
from action_fixture import ActionProvider
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.card_metadata import CardMetadata
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH, SCOPE
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import DAY, gallery_fixture
from identity_harness import ACCESS, MEMBER, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import credentials, envelope


class ExpiringProvider(ProviderFixture):
    def provider(self, request: httpx.Request) -> httpx.Response:
        response = super().provider(request)
        if (
            request.url.path.endswith("/token")
            and response.status_code == 200
            and parse_qs(request.content.decode()).get("grant_type") == ["authorization_code"]
        ):
            return httpx.Response(200, json={**response.json(), "expires_in": 180})
        return response


@pytest.mark.parametrize(
    "surface", ["detail", "inline-follow", "inline-reaction", "profile-follow"]
)
@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_action_recovery_has_no_mutation_replay(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"], surface: str
) -> None:
    fake = ExpiringProvider(initial_scope=SCOPE)
    provider = ActionProvider()
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET creator_id=? WHERE id IN (1,2)", (provider.creator,))
    module = "my-profile" if surface == "profile-follow" else "daily-gallery"
    manifest = tmp_path / f"modules/{module}/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path(f"modules/{module}/app.json").read_bytes())

    browser_identity: list[BrowserIdentity] = []

    def launch_identity(callback: str) -> BrowserIdentity:
        identity = BrowserIdentity(fake.build(tmp_path, callback), secure=False)
        browser_identity.append(identity)
        return identity

    def grant() -> tuple[int, str] | None:
        return browser_identity[0].identity.collection_credential(require_social=True)

    def action_upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        request.headers["authorization"] = f"Bearer {credentials()[1]}"
        return provider(request)

    def profile_upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        assert request.url.host == "civitai.red" and request.method == "GET"
        if request.url.path.endswith("/user.getFollowingUsers"):
            return envelope([])
        assert request.url.path.endswith("/image.getInfinite")
        query = json.loads(request.url.params["input"])["json"]
        assert "reactions" in query
        return envelope(
            {
                "items": [
                    {
                        "id": index,
                        "user": {"id": provider.creator, "username": "DailyTotal"},
                        "tags": [],
                        "reactions": [{"reaction": "Heart", "userId": MEMBER}],
                    }
                    for index in range(1, 13)
                ],
                "nextCursor": None,
            }
        )

    activity = SocialGateway(grant, httpx.MockTransport(profile_upstream))
    snapshots = SocialSnapshots(tmp_path / "social.json", activity)
    features = ProfileFeatures(activity)

    def decoration_upstream(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        assert request.url.host == "civitai.red"
        method = request.url.path.rsplit("/", 1)[-1].split(",")[0]
        items = [request["json"] for request in json.loads(request.url.params["input"]).values()]
        if method == "image.get":
            rows = [
                {"id": fields["id"], "reactions": [], "stats": {"heartCountAllTime": 22}}
                for fields in items
            ]
        else:
            assert method == "user.getCreator"
            rows = [
                {"id": provider.creator, "username": fields["username"], "followerCount": 10}
                for fields in items
            ]
        return httpx.Response(200, json=[envelope(row).json() for row in rows])

    def registry(services: LocalServices) -> ModuleRegistry:
        assert services.identity is not None
        identity = services.identity.identity
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            actions=GalleryActions(
                ActionWire(
                    lambda: identity.collection_credential(require_social=True),
                    httpx.MockTransport(action_upstream),
                )
            ),
            card_metadata=CardMetadata(
                SocialGateway(
                    lambda: identity.collection_credential(require_social=True),
                    httpx.MockTransport(decoration_upstream),
                ),
                FollowerCounts(tmp_path / "counts.sqlite"),
            ),
            social=snapshots if surface == "profile-follow" else None,
            profile_features=features if surface == "profile-follow" else None,
        )

    captures = Path("artifacts/foundation/session-write-recovery/captures")
    captures.mkdir(parents=True, exist_ok=True)
    with (
        snapshots.running(),
        features.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            module_factory=registry,
            identity_factory=launch_identity,
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            service_workers="block",
        )
        errors: list[str] = []
        writes: list[str] = []
        reads: list[str] = []
        status_checks: list[str] = []
        upstream_denials: list[int] = []
        failed_status = [False]
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "framenavigated",
            lambda frame: reads.append("navigation") if frame == page.main_frame else None,
        )

        def is_action(address: str, payload: str | None) -> bool:
            if "/api/app-gallery-actions?" in address:
                return True
            return "/api/app-profile?" in address and (
                "follow_creator=" in address
                or payload is not None
                and json.loads(payload).get("action") == "follow"
            )

        def route_browser(route: Route) -> None:
            address = route.request.url
            if address.startswith(AUTH + "/authorize?"):
                state, code = fake.issue_code(address)
                callback = app.url + "/oauth/callback?" + urlencode({"state": state, "code": code})
                route.fulfill(status=302, headers={"Location": callback})
                return
            assert address.startswith(app.url + "/"), "Unexpected browser destination"
            if is_action(address, route.request.post_data):
                (writes if route.request.method == "PUT" else reads).append("action")
            if address == app.url + "/api/bootstrap":
                status_checks.append("bootstrap")
                if failed_status[0]:
                    failed_status[0] = False
                    route.fulfill(status=503, json={"error": "Synthetic temporary transport"})
                    return
            route.continue_()

        page.route("**/*", route_browser)
        page.on(
            "response",
            lambda result: (
                upstream_denials.append(result.status)
                if is_action(result.url, result.request.post_data) and result.status >= 400
                else None
            ),
        )
        page.goto(app.url)
        page.get_by_role("button", name="Sign in with Civitai").click()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        assert fake.code_redeems == 1 and MEMBER in fake.enrolled
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        app_name = "My Profile" if surface == "profile-follow" else "Daily Gallery"
        page.get_by_role("button", name=f"Enable {app_name}").click()
        page.get_by_role("button", name=f"Open {app_name}").click()
        artwork = page.get_by_role("button", name="Open artwork by DailyTotal")
        if surface == "detail":
            artwork.click()
            selected = page.get_by_role("dialog")
            expect(selected.get_by_text("Collection record 2", exact=False)).to_be_visible()
            selected.get_by_role("button", name="Load account actions").click()
            control = selected.get_by_role("button", name="Follow creator", exact=True)
            recovered = control
        elif surface == "profile-follow":
            page.get_by_role("button", name="Import Civitai activity").click()
            selected = page.locator(
                ".profile-panel", has=page.get_by_role("heading", name="Worth Following")
            )
            control = selected.get_by_role("button", name="Follow DailyTotal", exact=True)
            recovered = control
        else:
            selected = page.locator(".artist-card", has=artwork)
            if surface == "inline-follow":
                control = selected.get_by_role("button", name="Follow DailyTotal", exact=True)
                recovered = control
            else:
                control = selected.get_by_role("button", name="Hearts: 22", exact=True)
                recovered = control
        expect(control).to_be_enabled()
        assert not provider.writes
        page.clock.install()
        original = selected.element_handle()
        assert original
        initial_reads = reads.copy()
        fake.civitai_down = True
        fake.clock += 181
        control.click()
        expect(
            page.get_by_text("Retrying account access automatically.", exact=False)
        ).to_be_visible()
        pending = (
            selected.get_by_role("button", name="Check follow status for DailyTotal", exact=True)
            if surface in {"inline-follow", "profile-follow"}
            else control
        )
        expect(pending).to_be_disabled()
        assert writes == ["action"] and not provider.writes and upstream_denials == [401]
        page.screenshot(path=captures / f"pending-{surface}-{width}.png")
        endpoint = (
            app.url + f"/api/app-profile?app_id=my-profile&follow_creator={provider.creator}"
            if surface == "profile-follow"
            else app.url + f"/api/app-gallery-actions?app_id=daily-gallery&day={DAY}&artwork=2"
        )
        with httpx.Client(
            timeout=5,
            trust_env=False,
            cookies={"discovery-session": "a" * 43},
        ) as outsider:
            no_session = outsider.get(endpoint)
            assert no_session.status_code == 401 and no_session.json() == {
                "error": "Sign-in required."
            }
        prior_status = len(status_checks)
        failed_status[0] = True
        with page.expect_response(
            lambda response: response.url == app.url + "/api/bootstrap"
        ) as check:
            page.clock.run_for(1_050)
        assert check.value.status == 503
        assert len(status_checks) == prior_status + 1
        expect(pending).to_be_disabled()
        fake.civitai_down = False
        fake.clock += 16
        page.clock.run_for(2_050)
        expect(recovered).to_be_enabled()
        assert fake.refreshes == 1
        assert original.evaluate("(node) => node.isConnected")
        if surface == "detail":
            expect(
                selected.get_by_text("Account access restored. No change was retried.")
            ).to_be_visible()
            expect(selected.get_by_text("Collection record 2", exact=False)).to_be_visible()
        elif surface == "profile-follow":
            expect(selected.get_by_role("heading", name="Worth Following")).to_be_visible()
        else:
            expect(
                selected.get_by_role("link", name="Open on Civitai", exact=False)
            ).to_have_attribute(
                "href",
                "https://civitai.com/images/2",
            )
        assert writes == ["action"] and reads == initial_reads + ["action"] and not provider.writes
        mismatch = page.request.get(endpoint + "&reading_scope=" + "0" * 32)
        assert mismatch.status == 409 and mismatch.json()["detail"]["code"] == "account-changed"
        page.screenshot(path=captures / f"restored-{surface}-{width}.png")
        recovered.click()
        if surface == "inline-reaction":
            expect(selected.get_by_role("button", name="Hearts: 22, reacted")).to_be_enabled()
            assert provider.writes == ["reaction.toggle"]
        else:
            expect(selected.get_by_role("button", name="Unfollow", exact=False)).to_be_enabled()
            assert provider.writes == ["user.toggleFollow"]
        assert writes == ["action", "action"]
        assert not errors, errors
        if surface == "detail":
            fake.civitai_down = True
            fake.clock += 61
            selected.get_by_role("button", name="Unfollow creator").click()
            expect(
                selected.get_by_text("Retrying account access automatically.", exact=False)
            ).to_be_visible()
            assert len(writes) == 3 and provider.writes == ["user.toggleFollow"]
            last_reads = reads.copy()
            fake.civitai_down = False
            fake.clock += 16
            if width == 768:
                # A departed artwork cannot restart a read after recovery.
                selected.get_by_role("button", name="Close detail").click()
                expect(selected).to_have_count(0)
                calls_before_departure = len(status_checks)
                page.clock.run_for(1_250)
                assert len(status_checks) == calls_before_departure
            else:
                # Provider identity change is a denial, not a resumable outage.
                fake.member = MEMBER + 1
                page.clock.run_for(1_250)
                expect(
                    selected.get_by_text("Sign in again to use account actions.", exact=False)
                ).to_be_visible()
                expect(selected.get_by_role("button", name="Unfollow creator")).to_have_count(0)
                assert page.request.get(endpoint).status == 401
            assert last_reads == reads
            assert len(writes) == 3 and provider.writes == ["user.toggleFollow"]
        browser.close()
