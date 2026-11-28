"""Provider auth and enrollment have independent UI, fixture and acceptance outcomes."""

from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from identity_harness import ACCESS, MEMBER, REFRESH, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_first_civitai_login_stays_pending_then_resumes_enrollment(
    tmp_path: Path, width: int, height: int
) -> None:
    fake = ProviderFixture(cloud_down=True)
    artifact = Path("artifacts/p3/separated-auth")
    artifact.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=False
            ),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, service_workers="block"
        )
        unexpected: list[str] = []
        page.on("pageerror", lambda error: unexpected.append(error.message))

        def route_browser(route: Route) -> None:
            address = route.request.url
            if address.startswith(AUTH + "/authorize?"):
                state, code = fake.issue_code(address)
                route.fulfill(
                    status=302,
                    headers={
                        "Location": app.url
                        + "/oauth/callback?"
                        + urlencode({"state": state, "code": code}),
                    },
                )
            elif address.startswith(app.url + "/"):
                route.continue_()
            else:
                unexpected.append("Unexpected remote request")
                route.abort()

        page.route("**/*", route_browser)
        page.goto(app.url)
        page.clock.install()
        page.get_by_role("button", name="Sign in with Civitai").click()
        expect(page.get_by_text("Signed in with Civitai.", exact=False)).to_be_visible()
        expect(page.get_by_text("We’ll retry automatically.", exact=False)).to_be_visible()
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert fake.code_redeems == fake.profile_reads == 1 and not fake.enrolled
        assert not (tmp_path / "identity.vault").exists()
        auth = page.context.request.get(app.url + "/api/bootstrap").json()
        assert auth["authenticated"] is False and auth["blocked"] == "enrollment-pending"
        assert page.context.request.get(app.url + "/api/settings").status == 401
        assert httpx.get(app.url + "/api/bootstrap", trust_env=False).json()["blocked"] == ""
        assert ACCESS not in page.content() and REFRESH not in page.content()
        page.screenshot(path=artifact / f"pending-{width}.png")
        page.goto(app.url + "/?signin=failed")
        expect(page.get_by_role("heading", name="Waiting for Discovery enrollment")).to_be_visible()
        dismiss = page.get_by_role("button", name="Dismiss sign-in error")
        expect(dismiss).to_be_visible()
        dismiss.click()
        expect(page.get_by_text("Signed in with Civitai.", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Sign out")).to_be_focused()
        assert page.context.request.get(app.url + "/api/settings").status == 401
        retry_count = fake.edge_operations.count("identityChallenge")
        # A server-side challenge counter advances before the browser receives
        # the reply and schedules its next retry. Observe the client timer too.
        page.evaluate("""() => {
            const schedule = window.setTimeout;
            window.enrollmentRetryScheduled = false;
            window.setTimeout = (callback, delay, ...args) => {
                const timer = schedule.call(window, callback, delay, ...args);
                if (delay === 66_000) window.enrollmentRetryScheduled = true;
                return timer;
            };
        }""")
        fake.clock += 36
        with page.expect_response(
            lambda response: response.url == app.url + "/api/bootstrap"
        ) as retry:
            page.clock.fast_forward(36_001)
        assert retry.value.json()["blocked"] == "enrollment-pending"
        expect(page.get_by_text("We’ll retry automatically.", exact=False)).to_be_visible()
        page.wait_for_function("() => window.enrollmentRetryScheduled", timeout=5_000)
        assert fake.edge_operations.count("identityChallenge") == retry_count + 1
        assert not fake.enrolled
        fake.clock += 66
        fake.cloud_down = False
        page.clock.fast_forward(66_001)
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible(
            timeout=10_000
        )
        assert fake.enrolled == {MEMBER} and fake.code_redeems == fake.profile_reads == 2
        assert page.context.request.get(app.url + "/api/settings").status == 200
        page.screenshot(path=artifact / f"recovered-{width}.png")
        assert not unexpected
        browser.close()
