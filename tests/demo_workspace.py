"""Run a browser-only acceptance workspace using real app code and test-only upstreams.

Run from the checkout with `uv run --locked python tests/demo_workspace.py`.
The optional --headed mode keeps the authenticated fixture window open until closed.
Never pass production data or credentials. The fixture has no external egress.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import secrets
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import httpx
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.archive import Archive
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import ListingGateway
from discovery_core.civitai_gateway import Page as MetadataPage
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, EdgeOperation
from discovery_core.content_mirror import ContentMirror
from discovery_core.data_http import DataServices
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.gallery_seen import SeenStore
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from discovery_core.state import SettingsStore
from discovery_core.time_machine import TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import CDN, VIDEO, gallery_fixture, sample_image
from identity_harness import MEMBER, ProviderFixture
from legacy_day_preview import PreviewMedia, seed_preview
from playwright.sync_api import Page, Route, expect, sync_playwright

APPS = (
    ("field-notes", "Field Notes"),
    ("daily-gallery", "Daily Gallery"),
    ("time-machine", "Time Machine"),
    ("my-profile", "My Profile"),
    ("community", "Community"),
)


class DemoCommunity:
    def __init__(self) -> None:
        self.used = 0

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        assert owner == MEMBER
        quota = {"used": self.used, "limit": 3, "resetsAt": "2026-11-30T00:00:00Z"}
        if operation == "status":
            return {
                "member": {"id": owner},
                "development": False,
                "quota": quota,
                "beta": {
                    "available": True,
                    "submissions": True,
                    "reporting": True,
                    "accessMode": "public",
                },
            }
        if operation == "gallery":
            return {
                "feedVersion": 3,
                "nextCursor": None,
                "items": [
                    {
                        "imageId": 21,
                        "creatorId": 452,
                        "recommender": "Demo Member",
                        "submittedAt": "2026-11-26T10:00:00Z",
                    },
                ],
            }
        if operation == "report":
            return {"reported": True}
        if operation == "recommend":
            self.used = min(self.used + 1, 3)
            quota["used"] = self.used
        return {"imageId": fields["artwork"], "quota": quota}


class DemoArtwork:
    def lookup(
        self, artwork: int, owner: int, allowed: object, deadline: float, *, tags: bool
    ) -> CommunityArt | None:
        if owner != MEMBER or artwork not in {21, 22}:
            return None
        return CommunityArt(artwork, 452, "Birch", "image", 1, CDN, None)


def app_package(app: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("app.json", (Path("modules") / app / "app.json").read_bytes())
    return output.getvalue()


def run(
    headed: bool,
    width: int,
    height: int,
    legacy_db: Path | None = None,
    legacy_day: date | None = None,
    legacy_media: bool = False,
) -> None:
    root = Path("artifacts/acceptance/workspaces") / secrets.token_hex(8)
    root.mkdir(parents=True)
    screenshots = Path(
        "artifacts/p7/legacy-design" if legacy_db else "artifacts/acceptance/screens"
    )
    screenshots.mkdir(parents=True, exist_ok=True)
    auth = ProviderFixture()
    archive = Archive(root / "archive.sqlite") if legacy_db else gallery_fixture(root)
    imported = (
        seed_preview(legacy_db, archive, legacy_day)
        if legacy_db is not None and legacy_day is not None
        else None
    )
    if imported:
        print(
            f"Loaded {imported.row_count} records from one v3 archive day ({legacy_day}).",
            flush=True,
        )
        archive.mark_trigger(int(time.time()))
    gallery = ArchiveGallery(archive)
    pixels = sample_image()
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())
    follow = {452}
    reacted = {1: "Heart"}
    data = DataServices(
        root,
        SettingsStore(root / "settings.json"),
        lambda: (MEMBER, "protocol-fixture") if auth.enrolled else None,
        lambda _level, _cursor, _stop: MetadataPage((), None),
    )

    def upstream(request: httpx.Request) -> httpx.Response:
        action = request.url.path.rsplit("/", 1)[-1]
        assert request.url.host == "civitai.red"
        assert request.headers.get("authorization") == "Bearer protocol-fixture"
        if request.url.path == "/api/v1/images":
            ident = int(request.url.params["userId"])
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": 21,
                            "userId": ident,
                            "username": "Birch",
                            "type": "image",
                            "browsingLevel": 1,
                            "createdAt": "2024-08-01T00:00:00Z",
                            "url": CDN,
                        },
                    ],
                    "metadata": {},
                },
            )
        if action == "image.getInfinite":
            query = json.loads(request.url.params["input"])["json"]
            author = 451 if "reactions" in query else query.get("userId", 452)
            value: object = {
                "items": [
                    {
                        "id": ident,
                        "user": {"id": author, "username": "Aster" if author == 451 else "Birch"},
                        "reactions": [{"reaction": "Heart", "userId": MEMBER}],
                        "tags": [{"name": "Luminous"}],
                        "modelVersionIds": [555],
                        "browsingLevel": 1,
                    }
                    for ident in range(1, 13)
                ],
                "nextCursor": None,
            }
        elif action == "user.getFollowingUsers":
            value = sorted(follow)
        elif action == "user.toggleFollow":
            follow.symmetric_difference_update(
                {json.loads(request.content)["json"]["targetUserId"]}
            )
            value = None
        elif action == "hiddenPreferences.getHidden":
            value = {"users": [], "tags": [], "images": [], "imageTags": []}
        elif request.url.params.get("batch") == "1":
            parameters = json.loads(request.url.params["input"])
            results = []
            for item in parameters.values():
                if action == "user.getCreator":
                    details = item["json"]
                    actor = details.get("id")
                    display = {451: "Aster", 452: "Birch"}
                    if actor is None and isinstance(name := details.get("username"), str):
                        actor = next(
                            (
                                i
                                for i, username in display.items()
                                if username.casefold() == name.casefold()
                            ),
                            None,
                        )
                    trait: object = (
                        {
                            "id": actor,
                            "username": display[actor],
                            "stats": {"followerCountAllTime": 30},
                        }
                        if actor in display
                        else None
                    )
                elif action == "tag.getVotableTags":
                    trait = [{"id": 7, "name": "Luminous"}]
                else:
                    trait = {"resources": []}
                results.append({"result": {"data": {"json": trait}}})
            return httpx.Response(200, json=results)
        elif action == "image.getUserReaction":
            value = reacted.get(json.loads(request.url.params["input"])["json"]["id"])
        else:
            raise AssertionError("Demo requested an unimplemented provider operation")
        return httpx.Response(200, json={"result": {"data": {"json": value}}})

    public_media = httpx.HTTPTransport(trust_env=False)
    legacy_adapter = (
        PreviewMedia(public_media, imported.public_sources) if imported and legacy_media else None
    )

    def provide_media(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == VIDEO:
            return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
        if str(request.url) == CDN:
            return httpx.Response(200, content=pixels, headers={"Content-Type": "image/png"})
        if imported and str(request.url) in imported.public_sources:
            if legacy_media:
                assert legacy_adapter is not None
                return legacy_adapter.read(request)
            if request.headers.get("accept", "").startswith("video/"):
                return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
            return httpx.Response(200, content=pixels, headers={"Content-Type": "image/png"})
        return httpx.Response(404)

    engine = httpx.MockTransport(upstream)
    wire = SocialGateway(data.credential, engine)
    content = ContentMirror(root, wire)
    social = SocialSnapshots(root / "demo-social.json", wire)
    profile = ProfileFeatures(wire)
    recommendations = Recommendations(
        gallery, wire, FollowerCounts(root / "creator-followers.sqlite")
    )
    history = TimeMachineJobs(
        TimeMachine(root / "demo-history.sqlite"),
        wire,
        ListingGateway(data.credential, engine=engine),
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            root,
            services.settings,
            services.recovery,
            lambda count: archive.previews(
                services.settings.read().core.preview_ratings, limit=count
            ),
            gallery,
            social,
            recommendations,
            content=content,
            seen=SeenStore(root / "demo-seen.sqlite"),
            actions=GalleryActions(ActionWire(data.credential, engine)),
            time_machine=history,
            profile_features=profile,
            community=Community(DemoCommunity(), DemoArtwork()),
        )

    with (
        public_media,
        social.running(),
        profile.lifecycle(),
        recommendations.running(),
        content.lifecycle(),
        history.lifecycle(),
        contextmanager(serve)(
            root,
            fixtures=False,
            identity_factory=lambda callback: BrowserIdentity(
                auth.build(root, callback), secure=False
            ),
            data=data,
            content=content,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(provide_media)),
            package_factory=lambda reg: PackageManager(root, reg),
            snapshot_web=True,
        ) as app,
        sync_playwright() as playwright,
    ):
        maximize = headed and width != 768
        browser = playwright.chromium.launch(
            headless=not headed, args=["--start-maximized"] if maximize else []
        )
        context = browser.new_context(
            viewport=None if maximize else {"width": width, "height": height},
            no_viewport=maximize,
            service_workers="block",
        )
        page = context.new_page()
        if maximize:
            chrome = context.new_cdp_session(page)
            window = chrome.send("Browser.getWindowForTarget")
            chrome.send(
                "Browser.setWindowBounds",
                {"windowId": window["windowId"], "bounds": {"windowState": "maximized"}},
            )
            page.wait_for_function("outerWidth >= screen.availWidth - 16")
            width, height = page.evaluate("[innerWidth, innerHeight]")
            chrome.detach()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on(
            "requestfailed",
            lambda req: (
                errors.append("Unexpected request failure")
                if req.failure != "net::ERR_ABORTED"
                else None
            ),
        )

        def route_browser(route: Route) -> None:
            if route.request.url.startswith(AUTH + "/authorize?"):
                state, code = auth.issue_code(route.request.url)
                route.fulfill(
                    status=302,
                    headers={
                        "Location": app.url
                        + "/oauth/callback?"
                        + urlencode({"state": state, "code": code})
                    },
                )
            elif route.request.url.startswith(app.url + "/"):
                route.continue_()
            else:
                errors.append("Non-fixture browser request was blocked")
                route.abort()

        page.route("**/*", route_browser)
        prefix = "V4 design preview" if imported else "Acceptance fixtures"
        page.add_init_script(
            f"document.addEventListener('DOMContentLoaded', () => {{document.title = {json.dumps(prefix + ' | ')} + document.title;}});"
        )
        page.goto(app.url)
        page.get_by_role("button", name="Sign in with Civitai").click()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        assert auth.enrolled == {MEMBER}
        shots(page, screenshots, "workspace", width)
        nav = page.get_by_role("navigation", name="Workspace")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        expect(page.get_by_label("Collection interval")).to_be_visible()
        expect(page.get_by_role("button", name="Save settings")).to_be_enabled()
        page.get_by_label("Theme").select_option("dark" if imported else "light")
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        expect(page.locator("html")).to_have_attribute(
            "data-theme", "dark" if imported else "light"
        )
        shots(page, screenshots, "settings", width)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        expect(page.get_by_role("heading", name="Storage")).to_be_visible()
        if not imported:
            page.get_by_role("button", name="Create backup").click()
            expect(page.get_by_text("Local backup saved.")).to_be_visible()
        shots(page, screenshots, "storage", width)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Diagnostics", exact=True).click()
        expect(page.get_by_text("Safe Mode is off.", exact=False)).to_be_visible()
        page.get_by_role("button", name="Turn on Safe Mode").click()
        expect(page.get_by_text("Safe Mode is on.", exact=False)).to_be_visible()
        shots(page, screenshots, "safe-mode", width)
        with page.expect_download() as report:
            page.get_by_role("button", name="Download report").click()
        assert "safe_mode_enabled" in report.value.path().read_text(encoding="utf-8")
        page.get_by_role("button", name="Turn off Safe Mode").click()
        expect(page.get_by_text("Safe Mode is off.", exact=False)).to_be_visible()
        shots(page, screenshots, "diagnostics", width)
        manager = nav.get_by_role("button", name="App Manager")
        manager.click()
        page.get_by_text("Manage packages and reviewed releases").click()
        for ident, name in APPS:
            package = app_package(ident)
            page.get_by_label("Or choose a .cadapp file").set_input_files(
                {
                    "name": ident + ".cadapp",
                    "mimeType": "application/zip",
                    "buffer": package,
                }
            )
            page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
            page.get_by_role("button", name="Install or update package").click()
            page.get_by_role("button", name="Enable " + name).click()
            expect(page.get_by_role("button", name="Open " + name)).to_be_visible()
        shots(page, screenshots, "app-manager", width)
        for ident, name in (APPS[0], APPS[2], APPS[3], APPS[4], APPS[1]):
            page.get_by_role("button", name="Open " + name).click()
            expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
            if ident == "community":
                expect(page.get_by_role("button", name="Open artwork by Birch")).to_be_visible()
            elif ident == "daily-gallery":
                if legacy_day:
                    archive_date = page.get_by_label("Archive date")
                    expect(archive_date).to_be_visible()
                    archive_date.fill(legacy_day.isoformat())
                    page.get_by_role("button", name="Show artists").click()
                    expect(page.locator(".artist-card").first).to_be_visible(timeout=15_000)
                    if legacy_media:
                        try:
                            expect(
                                page.locator('.artist-preview img[data-loaded="true"]').nth(2)
                            ).to_be_visible(timeout=15_000)
                        except AssertionError:
                            print(
                                "No public thumbnail finished within the initial preview wait.",
                                flush=True,
                            )
                else:
                    expect(
                        page.get_by_role("button", name="Open artwork by DailyTotal")
                    ).to_be_visible()
            shots(page, screenshots, ident, width)
            if ident != "daily-gallery":
                page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        if not legacy_media:
            assert not errors, errors
        print(f"Verified workspace at {width} x {height}.", flush=True)
        if headed:
            print(
                "Demo is open in a separate Chromium window. Its identity is synthetic.",
                flush=True,
            )
            while not page.is_closed():
                try:
                    page.wait_for_timeout(750)
                except Exception:
                    if not page.is_closed():
                        raise
        browser.close()


def shots(page: Page, root: Path, label: str, width: int) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=root / f"{label}-{width}.png", full_page=True, animations="disabled")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Keep the synthetic workspace open in a visible browser.",
    )
    parser.add_argument("--tablet", action="store_true", help="Use the 768x1024 audit viewport.")
    parser.add_argument(
        "--legacy-db",
        type=Path,
        default=os.environ.get("DISCOVERY_PREVIEW_V3"),
        help="Read-only v3 history.sqlite3 source.",
    )
    parser.add_argument(
        "--legacy-day", type=date.fromisoformat, help="One Chicago archive day as YYYY-MM-DD."
    )
    parser.add_argument(
        "--legacy-media",
        action="store_true",
        help="Allow anonymous PG and PG-13 media from the recorded Civitai CDN URLs.",
    )
    args = parser.parse_args()
    if bool(args.legacy_db) != bool(args.legacy_day) or args.legacy_media and not args.legacy_db:
        parser.error(
            "Provide the v3 database and a single day together before enabling legacy media."
        )
    try:
        run(
            args.headed,
            768 if args.tablet else 1440,
            1024 if args.tablet else 900,
            args.legacy_db,
            args.legacy_day,
            args.legacy_media,
        )
    except sqlite3.Error:
        raise SystemExit("SQLite could not load the requested archive preview.") from None
