import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/p5/modules")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_independent_apps_runtime(tmp_path: Path, width: int, height: int) -> None:
    template = tmp_path / "external-template"
    shutil.copytree(Path("templates/module"), template)
    destination = tmp_path / "modules" / "studio-companion"
    node = shutil.which("node")
    assert node is not None
    # The script is the checked-in SDK template, never code from an installed module.
    subprocess.run([node, "build.mjs", str(destination)], cwd=template, check=True, timeout=15)  # noqa: S603
    assert [p.name for p in destination.iterdir()] == ["app.json"]
    shutil.copytree(Path("modules/field-notes"), tmp_path / "modules" / "field-notes")
    bad = tmp_path / "modules" / "invalid-demo"
    bad.mkdir()
    (bad / "app.json").write_text('{"entry":"unexpected-script.mjs"}', encoding="utf-8")

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [
                {"id": 9, "creator": "Synthetic Artist", "media_type": "image"},
            ],
        )

    started = contextmanager(serve)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        started(tmp_path, fixtures=True, module_factory=registry) as app,
        sync_playwright() as chromium,
    ):
        browser = chromium.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []

        def only_owned(route: Route) -> None:
            if route.request.url.startswith(app.url + "/"):
                route.continue_()
            else:
                errors.append("Unexpected network target.")
                route.abort()

        page.route("**/*", only_owned)
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on("requestfailed", lambda req: errors.append(req.failure or "network"))
        page.on(
            "response",
            lambda response: (
                errors.append(str(response.status)) if response.status >= 400 else None
            ),
        )
        page.goto(app.url + "/?layout=stacked")
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        expect(page.get_by_text("One invalid package was rejected.", exact=False)).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"registry-{width}.png", full_page=True)
        page.get_by_role("button", name="Enable Field Notes").click()
        page.get_by_role("button", name="Enable Studio Companion").click()
        page.get_by_role("button", name="Open Field Notes").click()
        expect(page.get_by_role("heading", name="Recent creators")).to_be_visible()
        page.get_by_role("button", name="Compact cards").click()
        expect(page.get_by_role("button", name="Standard cards")).to_be_visible()
        page.get_by_role("button", name="Synthetic Artist").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).not_to_be_visible()
        page.screenshot(path=ARTIFACTS / f"field-notes-{width}.png", full_page=True)
        page.get_by_role("button", name="Publish signal").click()
        expect(page.get_by_text("App change saved.")).to_be_visible()
        page.get_by_role("button", name="Open companion").click()
        expect(page.get_by_text("Received signal: studio.signal")).to_be_visible()
        navigation = page.get_by_role("navigation")
        notes = page.get_by_role("button", name="Field Notes", exact=True)
        expect(navigation.get_by_role("button", name="Field Notes", exact=True)).to_have_count(0)
        studio = navigation.get_by_role("button", name="Studio Companion", exact=True)
        expect(studio).to_have_attribute("aria-current", "page")
        page.get_by_role("button", name="Account menu").click()
        notes.click()
        expect(page.get_by_role("heading", name="Recent creators")).to_be_visible()
        page.get_by_role("button", name="Account menu").click()
        expect(notes).to_have_attribute("aria-current", "page")
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Disable Studio Companion").click()
        expect(studio).to_have_count(0)
        page.get_by_role("button", name="Open Field Notes").click()
        expect(page.get_by_text("Companion capability unavailable.")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
