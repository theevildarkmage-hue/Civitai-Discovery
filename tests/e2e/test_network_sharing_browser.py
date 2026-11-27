from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core.identity_http import BrowserIdentity
from discovery_core.identity_transport import AUTH
from discovery_core.network import NetworkPolicy
from identity_harness import ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/foundation/network-sharing")


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_internal_https_share_reopens_as_a_separate_signed_out_browser(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    fake = ProviderFixture()
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            tls=True,
            tls_hostname="discovery.test",
            identity_factory=lambda callback: BrowserIdentity(
                fake.build(tmp_path, callback), secure=True
            ),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(
            args=["--disable-gpu-compositing", "--host-resolver-rules=MAP discovery.test 127.0.0.1"]
        )
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            ignore_https_errors=True,
            service_workers="block",
            permissions=["clipboard-read", "clipboard-write"],
        )
        failures: list[str] = []
        page.on("pageerror", lambda error: failures.append(error.message))

        def owned_request(route: Route) -> None:
            url = route.request.url
            if url.startswith(AUTH + "/authorize?"):
                state, code = fake.issue_code(url)
                callback = app.url + "/oauth/callback?" + urlencode({"state": state, "code": code})
                route.fulfill(status=302, headers={"Location": callback})
            elif url.startswith(app.url + "/"):
                route.continue_()
            else:
                failures.append("Unexpected external browser request")
                route.abort()

        page.route("**/*", owned_request)
        page.goto(app.url)
        page.get_by_role("button", name="Sign in with Civitai").click()
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        page.get_by_text("Internal network access", exact=True).click()
        expect(
            page.get_by_text("Internal HTTPS is configured on this installation.")
        ).to_be_visible()
        address = page.get_by_label("Shareable HTTPS address")
        expect(address).to_have_value(app.url + "/")
        expect(address).not_to_be_editable()
        page.get_by_role("button", name="Copy address").click()
        expect(page.get_by_text("Address copied.")).to_be_visible()
        shared = page.evaluate("navigator.clipboard.readText()")
        assert shared == app.url + "/"
        assert "session" not in shared and "?" not in shared
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        address.scroll_into_view_if_needed()
        page.screenshot(path=ARTIFACTS / f"share-{theme}-{width}.png")
        page.evaluate(
            "Object.defineProperty(navigator.clipboard, 'writeText', "
            "{value: async () => { throw new Error('Fixture clipboard rejection'); }})"
        )
        page.get_by_role("button", name="Copy address").click()
        expect(page.get_by_text("Clipboard access is unavailable.", exact=False)).to_be_visible()
        expect(address).to_be_focused()
        assert (
            address.evaluate("input => input.value.slice(input.selectionStart, input.selectionEnd)")
            == shared
        )

        # Context is isolated from the first browser's persisted cookies.
        other = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            ignore_https_errors=True,
            service_workers="block",
        )
        other.route("**/*", owned_request)
        other.goto(shared)
        expect(other.get_by_role("heading", name="Sign in to get started")).to_be_visible()
        expect(other.get_by_role("navigation")).to_have_count(0)
        assert other.evaluate("fetch('/api/network-sharing').then(r => r.status)") == 401
        assert other.evaluate("fetch('/api/settings').then(r => r.status)") == 401
        assert page.evaluate("fetch('/api/network-sharing').then(r => r.json())") == {
            "mode": "tls",
            "shareOrigin": app.url,
        }
        assert not failures
        browser.close()


def test_configured_proxy_address_has_no_loopback_or_insecure_fallback() -> None:
    proxy = NetworkPolicy.remote("https://discovery.test:443", tls=False, port=8907)
    assert proxy.bind_host == "127.0.0.1"
    assert proxy.sharing() == {"mode": "proxy", "shareOrigin": "https://discovery.test"}
    for name in ("127.0.0.7", "localhost", "app.localhost", "0.0.0.0"):  # noqa: S104 - addresses are never bound
        local = NetworkPolicy.remote(f"https://{name}:8907", tls=True, port=8907)
        assert local.sharing() == {"mode": "tls", "shareOrigin": None}


def test_loopback_network_status_does_not_invent_a_lan_address(tmp_path: Path) -> None:
    with (
        contextmanager(serve)(tmp_path, fixtures=True) as app,
        httpx.Client(base_url=app.url, trust_env=False, headers=app.headers) as api,
        sync_playwright() as playwright,
    ):
        assert api.get(
            "/api/network-sharing", headers={"Forwarded": "host=other.invalid"}
        ).json() == {
            "mode": "loopback",
            "shareOrigin": None,
        }
        browser = playwright.chromium.launch()
        page = browser.new_page(extra_http_headers=app.headers)
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        page.get_by_text("Internal network access", exact=True).click()
        expect(page.get_by_text("Only this device can open Discovery.")).to_be_visible()
        expect(page.get_by_text("Saving a local port never opens", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Copy address")).to_have_count(0)
        browser.close()
