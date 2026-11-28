from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from conftest import Harness
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p2/shell")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_workspace(local_app: Harness, width: int, height: int) -> None:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=local_app.headers,
            service_workers="block",
            color_scheme="dark",
        )

        def loopback_only(route: Route) -> None:
            if route.request.url.startswith(local_app.url + "/"):
                route.continue_()
            else:
                failures.append("Unexpected outbound network request")
                route.abort()

        page.route("**/*", loopback_only)
        page.on("pageerror", lambda error: failures.append(error.message))
        page.on(
            "requestfailed",
            lambda req: failures.append(f"{req.method} {urlsplit(req.url).path}: {req.failure}"),
        )
        page.on("console", lambda msg: failures.append(msg.text) if msg.type == "error" else None)
        responses: list[int] = []
        page.on("response", lambda response: responses.append(response.status))
        page.goto(local_app.url)
        expect(page.get_by_role("heading", name="Ready for your apps")).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"workspace-{width}.png")
        page.get_by_role("button", name="Open App Manager").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", name="App Manager")).to_be_focused()
        expect(page.get_by_text("No optional apps are installed.")).to_be_visible()
        page.get_by_role("button", name="Account menu").click()
        with page.expect_request_finished(
            lambda req: req.url == f"{local_app.url}/api/content-controls" and req.method == "GET"
        ):
            page.get_by_role("button", name="Settings", exact=True).click()
        expect(page.get_by_label("Local port")).to_have_value("8907")
        expect(page.get_by_role("checkbox", name="PG-13")).to_be_checked()
        page.screenshot(path=ARTIFACTS / f"settings-{width}.png", full_page=True)
        page.get_by_label("Theme").select_option("light")
        page.get_by_label("Local port").fill("8991")
        page.get_by_role("checkbox", name="PG-13").uncheck()
        # Wait for the refresh this save schedules before deliberately unloading the page.
        with page.expect_response(
            lambda response: (
                response.url == f"{local_app.url}/api/content-controls"
                and response.request.method == "GET"
            )
        ) as refreshed:
            page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        assert refreshed.value.ok
        refreshed.value.finished()
        page.reload()
        expect(page.get_by_label("Local port")).to_have_value("8991")
        expect(page.get_by_label("Theme")).to_have_value("light")
        expect(page.get_by_role("checkbox", name="PG-13")).not_to_be_checked()
        expect(page.locator("html")).to_have_attribute("data-theme", "light")
        expect(page.locator(".brand-lockup")).to_have_css("background-color", "rgb(23, 20, 33)")
        page.screenshot(path=ARTIFACTS / f"settings-light-{width}.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not [status for status in responses if status >= 400]
        assert not failures, failures
        page.get_by_label("Local port").fill("8765")
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Port 8765 is reserved for OAuth.")).to_be_visible()
        expect(page.get_by_label("Local port")).to_be_focused()
        expect(page.get_by_label("Local port")).to_have_attribute("aria-invalid", "true")
        assert responses.count(422) == 1
        page.screenshot(path=ARTIFACTS / f"invalid-port-{width}.png", full_page=True)
        page.get_by_role("button", name="Reload saved settings").click()
        expect(page.get_by_label("Local port")).to_have_value("8991")
        if width == 768:
            page.get_by_role("button", name="Account menu").click()
            page.get_by_role("button", name="Diagnostics", exact=True).click()
            expect(page.get_by_text("Safe Mode is off.", exact=False)).to_be_visible()
            page.get_by_role("button", name="Turn on Safe Mode").click()
            expect(page.get_by_text("Safe Mode is on.", exact=False)).to_be_visible()
            page.screenshot(path=ARTIFACTS / "recovery-768.png")
            with page.expect_download() as downloaded:
                page.get_by_role("button", name="Download report").click()
            assert downloaded.value.suggested_filename == "discovery-diagnostics.json"
            assert "safe_mode_enabled" in downloaded.value.path().read_text(encoding="utf-8")
            page.get_by_role("button", name="Turn off Safe Mode").click()
            expect(page.get_by_text("Safe Mode is off.", exact=False)).to_be_visible()
        browser.close()
    with httpx.Client(base_url=local_app.url, trust_env=False, headers=local_app.headers) as client:
        assert client.get("/api/settings").json()["values"]["port"] == 8991
        assert not client.get("/api/apps").json()["safeMode"]


def test_alternate_layout_uses_same_registry(local_app: Harness) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(extra_http_headers=local_app.headers, service_workers="block")
        page.goto(local_app.url + "/?layout=stacked")
        nav = page.get_by_role("navigation", name="Workspace")
        expect(nav).to_have_class("navigation navigation-stack")
        for name in ("App Manager", "Settings", "Diagnostics"):
            if name == "App Manager":
                nav.get_by_role("button", name=name).click()
            else:
                page.get_by_role("button", name="Account menu").click()
                page.get_by_role("button", name=name, exact=True).click()
            expect(page.get_by_role("heading", name=name)).to_be_visible()
        browser.close()
