from pathlib import Path

from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p2/shell")


def test_public_first_run_and_session_error(app_url: str) -> None:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, service_workers="block")

        def loopback(route: Route) -> None:
            if route.request.url.startswith(app_url + "/"):
                route.continue_()
            else:
                route.abort()

        page.route("**/*", loopback)
        page.goto(app_url)
        expect(page.get_by_role("heading", name="Sign in to get started")).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        page.screenshot(path=ARTIFACTS / "first-run-390.png")

        def unavailable(route: Route) -> None:
            expect(page.get_by_text("Connecting to the local server…")).to_be_visible()
            page.screenshot(path=ARTIFACTS / "loading-390.png")
            route.fulfill(status=503, json={"error": "Synthetic unavailability"})

        page.route("**/api/bootstrap", unavailable)
        page.reload()
        expect(
            page.get_by_text("The local session could not be checked.", exact=False)
        ).to_be_visible()
        page.screenshot(path=ARTIFACTS / "session-error-390.png")
        browser.close()
