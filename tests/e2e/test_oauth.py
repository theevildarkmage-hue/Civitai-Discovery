import time
from contextlib import contextmanager
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from threading import Event
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core import identity, identity_http
from discovery_core.account_avatar import AccountAvatar
from discovery_core.archive import Artwork, Window
from discovery_core.civitai_gateway import Page
from discovery_core.data_http import DataAction, DataServices
from discovery_core.identity import Identity
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from discovery_core.module_media import MediaRelay
from discovery_core.social_gateway import SocialGateway
from discovery_core.state import SettingsStore
from gallery_fixture import sample_image
from identity_harness import ACCESS, MEMBER, REFRESH, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p3/identity")


@pytest.mark.parametrize(("width", "height", "lost_proof"), [(1440, 900, False), (768, 1024, True)])
def test_browser_withdrawal_after_cookie_expiry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    height: int,
    lost_proof: bool,
) -> None:
    monkeypatch.setattr(identity, "SESSION_TTL", 4)
    monkeypatch.setattr(identity_http, "SESSION_TTL", 4)
    fake = ProviderFixture()
    auth: Identity
    fetch_started, release = Event(), Event()
    now = datetime(2026, 2, 2, 17, tzinfo=UTC)
    window = Window.on(date(2026, 2, 1), "morning")

    def browser_identity(callback: str) -> BrowserIdentity:
        nonlocal auth
        auth = fake.build(tmp_path, callback)
        auth.clock = time.time
        return BrowserIdentity(auth, secure=False)

    def fetch(rating: int, _cursor: str | None, _cancel: Event) -> Page:
        fetch_started.set()
        assert release.wait(15)
        return Page((Artwork(71, window.start_ms + 1, "Fixture artist", rating=rating),), None)

    data = DataServices(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        lambda: auth.collection_credential(),
        fetch,
        clock=lambda: now,
    )
    with (
        contextmanager(serve)(
            tmp_path, fixtures=False, identity_factory=browser_identity, data=data
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, service_workers="block"
        )

        def consent(route: Route) -> None:
            state, code = fake.issue_code(route.request.url)
            location = app.url + "/oauth/callback?" + urlencode({"state": state, "code": code})
            route.fulfill(status=302, headers={"Location": location})

        page.route(AUTH + "/authorize?**", consent)
        page.goto(app.url)
        page.get_by_role("button", name="Sign in with Civitai").click()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        proof = next(c for c in page.context.cookies() if c["name"] == "discovery-withdrawal")
        assert proof["path"] == "/api/auth/logout" and proof["httpOnly"]
        assert proof["sameSite"] == "Strict"
        if lost_proof:
            page.context.clear_cookies(name="discovery-withdrawal")
        else:
            data.perform(DataAction(action="refresh", day=window.day), manual_worker=False)
        page.get_by_role("button", name="Account menu").click()
        with data.running():
            try:
                if not lost_proof:
                    assert fetch_started.wait(5)
                deadline = time.monotonic() + 7
                while any(c["name"] == "discovery-session" for c in page.context.cookies()):
                    assert time.monotonic() < deadline, (
                        "The browser did not expire its real session cookie"
                    )
                    time.sleep(0.05)
                assert page.request.get(app.url + "/api/settings").status == 401
                assert auth.vault.load().civitai is not None
                with page.expect_response("**/api/auth/logout") as logout:
                    page.get_by_role("button", name="Sign out", exact=True).click()
                if lost_proof:
                    assert logout.value.status == 409
                    expect(
                        page.get_by_text("No matching sign-in was found", exact=False)
                    ).to_be_visible()
                    expect(page.get_by_role("navigation")).to_have_count(0)
                    assert auth.vault.load().civitai is not None
                    assert fake.logout_calls == 0
                else:
                    assert logout.value.status == 200
                    expect(page.get_by_role("button", name="Sign in with Civitai")).to_be_visible()
                    saved = auth.vault.load()
                    assert (
                        saved.civitai is None
                        and saved.cloud is None
                        and saved.withdrawal_digest is None
                    )
                    assert auth.collection_credential() is None
            finally:
                release.set()
        if not lost_proof:
            with data.archive.connection() as connection:
                assert (
                    connection.execute("SELECT COUNT(*) FROM metadata WHERE id=71").fetchone()[0]
                    == 0
                )
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=ARTIFACTS / f"withdrawal-expiry-{width}.png")
        browser.close()


def test_isolated_browsers_can_start_and_finish_independent_sign_in(tmp_path: Path) -> None:
    fake = ProviderFixture()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=False
            ),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        first = browser.new_page(viewport={"width": 1440, "height": 900})
        second = browser.new_page(viewport={"width": 768, "height": 1024})

        def consent(route: Route) -> None:
            state, code = fake.issue_code(route.request.url)
            target = app.url + "/oauth/callback?"
            approve = escape(target + urlencode({"state": state, "code": code}))
            cancel = escape(target + urlencode({"state": state, "error": "access_denied"}))
            route.fulfill(
                content_type="text/html",
                body=f'<a href="{approve}">Approve fixture account</a><a href="{cancel}">Cancel</a>',
            )

        for page in (first, second):
            page.route(AUTH + "/authorize?**", consent)
            page.goto(app.url)
            page.get_by_role("button", name="Sign in with Civitai").click()
            expect(page.get_by_role("link", name="Approve fixture account")).to_be_visible()

        second.get_by_role("link", name="Cancel").click()
        expect(second.get_by_role("button", name="Sign in with Civitai")).to_be_visible()
        assert fake.code_redeems == 0
        first.get_by_role("link", name="Approve fixture account").click()
        expect(first.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        assert fake.code_redeems == 1
        assert not any("discovery-session" in item["name"] for item in second.context.cookies())
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        first.screenshot(path=ARTIFACTS / "independent-accepted-desktop.png")
        second.screenshot(path=ARTIFACTS / "independent-canceled-tablet.png")
        browser.close()


@pytest.mark.parametrize(
    ("width", "height", "tls"), [(1440, 900, False), (768, 1024, True), (390, 844, False)]
)
def test_browser_oauth_and_logout(tmp_path: Path, width: int, height: int, tls: bool) -> None:
    fake = ProviderFixture()
    started = contextmanager(serve)
    source = "https://image.civitai.com/fixture/owner.png"

    def artwork(request: httpx.Request) -> httpx.Response:
        if str(request.url) == source:
            assert "authorization" not in request.headers
            return httpx.Response(
                200, content=sample_image(), headers={"Content-Type": "image/png"}
            )
        assert request.url.path.endswith("user.getCreator")
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        return httpx.Response(
            200,
            json=[
                {"result": {"data": {"json": {"id": MEMBER, "profilePicture": {"url": source}}}}}
            ],
        )

    wire = httpx.MockTransport(artwork)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        started(
            tmp_path,
            fixtures=False,
            tls=tls,
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=tls
            ),
            account_avatar=AccountAvatar(
                SocialGateway(lambda: (MEMBER, ACCESS), wire), MediaRelay(wire)
            ),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            service_workers="block",
            ignore_https_errors=tls,
        )
        unexpected: list[str] = []
        page.on("pageerror", lambda error: unexpected.append(error.message))
        page.on("console", lambda msg: unexpected.append(msg.text) if msg.type == "error" else None)
        page.on(
            "response",
            lambda response: (
                unexpected.append(str(response.status)) if response.status >= 400 else None
            ),
        )

        def route_browser(route: Route) -> None:
            address = route.request.url
            if address.startswith(AUTH + "/authorize?"):
                state, code = fake.issue_code(address)
                callback = app.url + "/oauth/callback?" + urlencode({"state": state, "code": code})
                route.fulfill(status=302, headers={"Location": callback})
            elif address.startswith(app.url + "/"):
                route.continue_()
            else:
                unexpected.append("Unexpected remote request")
                route.abort()

        page.route("**/*", route_browser)
        page.goto(app.url)
        signin = page.get_by_role("button", name="Sign in with Civitai")
        expect(signin).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"signin-{width}.png")
        signin.click()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        avatar = page.locator("#account-avatar")
        expect(avatar).to_be_visible()
        expect(avatar).to_have_attribute("src", "/api/account/avatar")
        assert avatar.evaluate("img => img.naturalWidth") > 0
        assert page.url.rstrip("/") == app.url
        assert "discovery-session" not in page.evaluate("document.cookie")
        cookies = page.context.cookies()
        key = "__Host-discovery-session" if tls else "discovery-session"
        session_cookie = next(cookie for cookie in cookies if cookie["name"] == key)
        assert session_cookie["httpOnly"] and session_cookie["secure"] is tls
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert ACCESS not in page.content() and REFRESH not in page.content()
        page.screenshot(path=ARTIFACTS / f"verified-{width}.png")

        page.clock.install()
        fake.cloud_down = True
        fake.clock += 901
        page.reload()
        expect(page.get_by_text("Community is unavailable.", exact=False)).to_be_visible()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"supabase-outage-{width}.png")
        fake.cloud_down = False
        fake.clock += 36
        page.clock.fast_forward(36_001)
        expect(page.get_by_text("Community is unavailable.", exact=False)).to_be_hidden()

        fake.civitai_down = True
        fake.clock += 61
        page.reload()
        expect(
            page.get_by_text("Local features require a connection.", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        page.screenshot(path=ARTIFACTS / f"civitai-outage-{width}.png")

        fake.civitai_down = False
        fake.cloud_down = False
        fake.clock += 16
        page.reload()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Sign out").click()
        expect(signin).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        assert page.request.get(app.url + "/api/account/avatar").status == 401
        assert not unexpected, unexpected
        browser.close()
