from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p1/smoke")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_built_shell(app_url: str, width: int, height: int) -> None:
    failures: list[str] = []
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, service_workers="block"
        )
        page.on("pageerror", lambda error: failures.append(error.message))
        page.on(
            "requestfailed",
            lambda request: failures.append(
                f"{request.method} {urlsplit(request.url).path}: {request.failure}"
            ),
        )
        page.on("console", lambda msg: failures.append(msg.text) if msg.type == "error" else None)
        page.on(
            "response",
            lambda response: (
                failures.append(str(response.status)) if response.status >= 400 else None
            ),
        )

        def owned_loopback(route: Route) -> None:
            if route.request.url.startswith(app_url + "/"):
                route.continue_()
            else:
                route.abort()

        page.route("**/*", owned_loopback)
        for _ in range(2):
            with page.expect_response(
                lambda response: response.url == f"{app_url}/healthz"
            ) as health:
                page.goto(app_url)
            assert health.value.ok and health.value.json() == {"status": "ok"}
            expect(page.get_by_role("heading", name="Civitai Discovery")).to_be_visible()
            expect(page.get_by_role("heading", name="Sign in to get started")).to_be_visible()
            expect(page.get_by_role("status")).to_have_text("Local server is running")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=ARTIFACTS / f"ready-{width}.png")
        assert not failures, failures
        browser.close()


def test_health_unavailable(app_url: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})

        def simulate_unavailable(route: Route) -> None:
            if route.request.url == f"{app_url}/healthz":
                route.fulfill(status=503, json={"status": "unavailable"})
            elif route.request.url.startswith(app_url + "/"):
                route.continue_()
            else:
                route.abort()

        page.route("**/*", simulate_unavailable)
        page.goto(app_url)
        expect(page.get_by_role("status")).to_have_text(
            "Local server is unavailable. Reload to try again."
        )
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=ARTIFACTS / "unavailable-390.png")
        browser.close()
