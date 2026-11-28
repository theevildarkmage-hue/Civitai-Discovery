from dataclasses import replace
from pathlib import Path

import pytest
from discovery_core.identity_http import BrowserIdentity
from discovery_core.main import WEB, LocalServices, build_local_server, create_app
from discovery_core.network import NetworkPolicy
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from identity_harness import ProviderFixture

ORIGIN = "http://127.0.0.1:8907"
PUBLIC = {
    ("GET", "/"),
    ("GET", "/healthz"),
    ("GET", "/api/bootstrap"),
    ("GET", "/oauth/callback"),
    ("POST", "/api/auth/start"),
    ("POST", "/api/auth/logout"),
}


def test_routes_require_identity_unless_explicitly_public(tmp_path: Path) -> None:
    policy = NetworkPolicy.loopback(8907)
    identity = ProviderFixture().build(tmp_path, f"{ORIGIN}/oauth/callback")
    services = replace(
        LocalServices.from_root(tmp_path, policy),
        identity=BrowserIdentity(identity, secure=False),
    )
    app = create_app(services)
    reached: set[str] = set()

    @app.get("/api/unclassified")
    def unclassified_read() -> dict[str, bool]:
        reached.add("read")
        return {"private": True}

    @app.post("/healthz")
    def unclassified_method() -> dict[str, bool]:
        reached.add("new method")
        return {"private": True}

    @app.get("/openapi.json")
    def unclassified_at_disabled_documentation_path() -> dict[str, bool]:
        reached.add("docs path")
        return {"private": True}

    @app.get("/assets/private")
    def unclassified_under_mount() -> dict[str, bool]:
        reached.add("asset prefix")
        return {"private": True}

    # Deliberately make the private route win the router, even under the public prefix.
    app.routes.insert(0, app.routes.pop())

    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        exercised = set()
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in route.methods or ():
                key = (method, route.path)
                response = client.request(method, route.path, headers={"Origin": ORIGIN})
                if key in PUBLIC:
                    assert response.status_code != 401, key
                    exercised.add(key)
                else:
                    assert response.status_code == 401, key
        assert exercised == PUBLIC
        name = next((WEB / "assets").glob("*.js")).name
        assert client.get(f"/assets/{name}").status_code == 200
        assert client.head(f"/assets/{name}").status_code == 200
        assert client.get("/assets/missing-fixture").status_code == 404
        assert client.post(f"/assets/{name}", headers={"Origin": ORIGIN}).status_code == 401
    assert not reached


@pytest.mark.parametrize("mode", ["loopback", "tls", "proxy"])
def test_http_metadata_never_echoes_value_and_hsts_is_only_on_the_configured_https_origin(
    tmp_path: Path, mode: str
) -> None:
    origin = ORIGIN if mode == "loopback" else "https://discovery.test:8907"
    policy = (
        NetworkPolicy.loopback(8907)
        if mode == "loopback"
        else NetworkPolicy.remote(origin, tls=mode == "tls", port=8907)
    )
    services = replace(LocalServices.from_root(tmp_path, policy), authorize=lambda _: True)
    app = create_app(services)
    with TestClient(app, base_url=origin) as client:
        rejected = client.get(
            "/api/app-gallery", params={"app_id": "test-module", "day": "private-value-canary"}
        )
        assert rejected.status_code == 422
        assert "private-value-canary" not in rejected.text
        assert rejected.headers.get("strict-transport-security") == (
            None if mode == "loopback" else "max-age=86400"
        )
        wrong_host = client.get("/healthz", headers={"Host": "unapproved.test:8907"})
        assert wrong_host.status_code == 403
        assert "strict-transport-security" not in wrong_host.headers
    assert not build_local_server(services, 8907).config.server_header
