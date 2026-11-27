import secrets
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import serve
from discovery_core.identity_http import (
    LEGACY_CALLBACK,
    LEGACY_CLIENT_ID,
    BrowserIdentity,
    make_identity,
)
from discovery_core.identity_transport import AUTH, SCOPE
from discovery_core.network import NetworkPolicy
from identity_harness import EDGE
from playwright.sync_api import Route, expect, sync_playwright


def test_explicit_operator_client_leaves_public_flow_and_callback_bound(tmp_path: Path) -> None:
    root = tmp_path / "application"
    key_file = tmp_path / "isolated-key.bin"
    key_file.write_bytes(secrets.token_bytes(32))
    key_file.chmod(0o600)
    observed: list[dict[str, list[str]]] = []
    challenges: list[str] = []
    unexpected: list[str] = []
    browser_errors: list[str] = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and str(request.url) == EDGE
        challenges.append("simulated challenge unavailable")
        return httpx.Response(503)

    def configured(redirect: str) -> BrowserIdentity:
        port = urlsplit(redirect).port
        assert port is not None
        identity = make_identity(
            root,
            key_file,
            "operator-fixture-public",
            redirect,
            EDGE,
            NetworkPolicy.loopback(port),
        )
        identity.provider.transport.engine = httpx.MockTransport(unavailable)
        return BrowserIdentity(identity, secure=False)

    with (
        contextmanager(serve)(root, fixtures=False, identity_factory=configured) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            service_workers="block", viewport={"width": 1440, "height": 900}, color_scheme="dark"
        )
        page.on("pageerror", lambda error: browser_errors.append(str(error)))

        def owned_request(route: Route) -> None:
            url = route.request.url
            if url.startswith(AUTH + "/authorize?"):
                observed.append(parse_qs(urlsplit(url).query))
                route.fulfill(status=200, body="Synthetic authorization endpoint")
            elif url.startswith(app.url + "/"):
                route.continue_()
            else:
                unexpected.append(urlsplit(url).hostname or "missing host")
                route.abort()

        page.route("**/*", owned_request)
        page.goto(app.url)
        sign_in = page.get_by_role("button", name="Sign in with Civitai", exact=True)
        expect(sign_in).to_be_enabled()
        screenshots = Path("artifacts/foundation/operator-oauth")
        screenshots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screenshots / "landing-dark-1440.png", animations="disabled")
        sign_in.click()
        expect(page.get_by_text("Synthetic authorization endpoint")).to_be_visible()
        assert len(observed) == 1
        assert challenges == ["simulated challenge unavailable"]
        auth = observed[0]
        assert auth["client_id"] == ["operator-fixture-public"]
        assert auth["redirect_uri"] == [app.url + "/oauth/callback"]
        assert auth["scope"] == [f"openid offline_access {SCOPE}"]
        assert auth["code_challenge_method"] == ["S256"]
        assert "client_secret" not in auth and "code_verifier" not in auth
        assert not (root / "identity.vault").exists()
        assert not browser_errors and not unexpected
        browser.close()

    network = NetworkPolicy.loopback(8908)
    legacy = make_identity(root, key_file, LEGACY_CLIENT_ID, LEGACY_CALLBACK, EDGE, network)
    assert legacy.provider.redirect_uri == LEGACY_CALLBACK
    with pytest.raises(ValueError, match="Invalid Civitai OAuth client identifier"):
        make_identity(root, key_file, "invalid client", LEGACY_CALLBACK, EDGE, network)
    for callback in (
        "http://localhost:8765/oauth/callback?next=elsewhere",
        "http://localhost:8908/elsewhere",
        "https://wrong-origin.test/oauth/callback",
    ):
        with pytest.raises(ValueError, match="exact registered server origin"):
            make_identity(root, key_file, "operator-fixture-public", callback, EDGE, network)
