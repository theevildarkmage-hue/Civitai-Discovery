from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import pytest
from conftest import serve
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from identity_harness import ACCESS, REFRESH, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p3/identity")


@pytest.mark.parametrize(
    ("width", "height", "tls"), [(1440, 900, False), (768, 1024, True), (390, 844, False)]
)
def test_browser_oauth_and_logout(tmp_path: Path, width: int, height: int, tls: bool) -> None:
    fake = ProviderFixture()
    started = contextmanager(serve)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        started(
            tmp_path,
            fixtures=False,
            tls=tls,
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=tls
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
        page.get_by_role("button", name="Sign out").click()
        expect(signin).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        assert not unexpected, unexpected
        browser.close()
