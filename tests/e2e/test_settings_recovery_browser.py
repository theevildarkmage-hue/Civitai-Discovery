import errno
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
from conftest import serve
from discovery_core.state import CorePreferences, CoreSettingsUpdate, SettingsStore
from gallery_fixture import gallery_fixture
from playwright.sync_api import Route, expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_delayed_settings_read_never_discards_an_allowed_edit(
    tmp_path: Path, width: int, height: int
) -> None:
    with contextmanager(serve)(tmp_path, fixtures=True) as app, sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        held: list[Route] = []

        def wait_for_settings(route: Route) -> None:
            if route.request.method == "GET":
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/settings", wait_for_settings)
        with page.expect_request(
            lambda req: req.url.endswith("/api/settings") and req.method == "GET"
        ):
            page.get_by_role("button", name="Settings", exact=True).click()
        theme = page.get_by_role("combobox", name="Theme", exact=True)
        port = page.get_by_role("spinbutton", name="Local port")
        save = page.get_by_role("button", name="Save settings")
        expect(theme).to_be_disabled(timeout=1000)
        expect(port).to_be_disabled()
        expect(page.get_by_role("checkbox", name="Collect automatically")).to_be_disabled()
        expect(page.get_by_role("combobox", name="Collection interval")).to_be_disabled()
        expect(
            page.get_by_role("checkbox", name="Check for application updates automatically")
        ).to_be_disabled()
        expect(save).to_be_disabled()
        expect(page.locator("#settings-form")).to_have_attribute("aria-busy", "true")
        expect(page.get_by_text("Loading saved settings…")).to_be_visible()
        assert len(held) == 1
        output = Path("artifacts/foundation/settings-recovery/captures")
        output.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=output / f"loading-{width}.png")
        held[0].continue_()
        expect(theme).to_be_enabled()
        assert page.locator("#settings-form").get_attribute("aria-busy") is None
        expect(port).to_be_enabled()
        expect(page.get_by_text("Loading saved settings…")).to_be_hidden()
        expect(theme).to_have_value("system")
        theme.select_option("dark")
        save.click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        expect(save).to_be_focused()
        assert app.services.settings.read().core.theme == "dark"
        assert not errors
        page.screenshot(path=output / f"loaded-save-{width}.png")
        browser.close()


@pytest.mark.parametrize(("width", "height", "scheme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_full_drive_does_not_report_a_save_or_change_the_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    height: int,
    scheme: Literal["dark", "light"],
) -> None:
    settings = tmp_path / "settings.json"
    archive = gallery_fixture(tmp_path)
    source = archive.path.read_bytes()
    previous = SettingsStore(settings).update_core(
        CoreSettingsUpdate(revision=0, values=CorePreferences(theme="dark", collection_auto=False))
    )
    original = settings.read_bytes()
    original_replace = os.replace
    full = True

    def replace_so_long_as_space_available(source_path: str | Path, target: str | Path) -> None:
        if full and Path(target) == settings:
            raise OSError(errno.ENOSPC, "filesystem failure", "private diagnostic canary")
        original_replace(source_path, target)

    monkeypatch.setattr(os, "replace", replace_so_long_as_space_available)
    with contextmanager(serve)(tmp_path, fixtures=True) as app, sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=scheme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        theme = page.get_by_role("combobox", name="Theme", exact=True)
        expect(theme).to_have_value("dark")
        save = page.get_by_role("button", name="Save settings")
        theme.select_option("light")
        with page.expect_response(
            lambda res: res.url.endswith("/api/settings") and res.request.method == "PUT"
        ) as result:
            save.click()
        assert result.value.status == 503
        assert "private diagnostic canary" not in result.value.text()
        expect(page.get_by_text("Could not save local settings.", exact=False)).to_be_visible()
        expect(page.get_by_text("Settings saved.", exact=True)).to_have_count(0)
        expect(theme).to_have_value("light")
        expect(save).to_be_enabled()
        assert settings.read_bytes() == original
        assert archive.path.read_bytes() == source
        assert not list(tmp_path.glob(".settings.json.*"))
        output = Path("artifacts/foundation/settings-recovery/captures")
        output.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=output / f"failed-{width}.png")
        full = False
        save.click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        assert SettingsStore(settings).read().revision == previous.revision + 1
        page.reload()
        expect(theme).to_have_value("light")
        page.screenshot(path=output / f"recovered-{width}.png")
        assert archive.path.read_bytes() == source and not errors
        browser.close()


def test_running_settings_reports_damaged_file_without_overwriting_it(tmp_path: Path) -> None:
    settings = tmp_path / "settings.json"
    SettingsStore(settings).update_core(
        CoreSettingsUpdate(revision=0, values=CorePreferences(collection_auto=False))
    )
    previous = settings.read_bytes()
    archive = gallery_fixture(tmp_path)
    source = archive.path.read_bytes()
    damaged = b'{"invalid": "diagnostic-canary"'
    with contextmanager(serve)(tmp_path, fixtures=True) as app, sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(extra_http_headers=app.headers, service_workers="block")
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        theme = page.get_by_role("combobox", name="Theme", exact=True)
        save = page.get_by_role("button", name="Save settings", exact=True)
        expect(save).to_be_enabled()
        expect(theme).to_have_value("system")
        settings.write_bytes(damaged)
        reload = page.get_by_role("button", name="Reload saved settings")
        with page.expect_response(
            lambda result: result.url.endswith("/api/settings") and result.request.method == "GET"
        ) as result:
            reload.click()
        assert result.value.status == 503 and "diagnostic-canary" not in result.value.text()
        expect(page.get_by_text("Local settings could not be read.", exact=False)).to_be_visible()
        expect(reload).to_be_focused()
        expect(save).to_be_disabled()
        assert settings.read_bytes() == damaged
        settings.write_bytes(previous)
        reload.click()
        expect(page.get_by_text("Local settings could not be read.", exact=False)).to_be_hidden()
        expect(theme).to_have_value("system")
        expect(save).to_be_enabled()
        assert settings.read_bytes() == previous
        assert archive.path.read_bytes() == source
        browser.close()
