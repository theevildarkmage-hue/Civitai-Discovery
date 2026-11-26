import httpx


def test_public_health_and_no_api_discovery(app_url: str) -> None:
    with httpx.Client(base_url=app_url, trust_env=False) as client:
        response = client.get("/healthz")
        assert response.json() == {"status": "ok"}
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/docs").status_code == 404


def test_health_rejects_external_host(app_url: str) -> None:
    with httpx.Client(base_url=app_url, trust_env=False) as client:
        assert client.get("/healthz", headers={"Host": "unknown.invalid"}).status_code == 403
