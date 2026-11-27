from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
from conftest import serve
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_settings_saves_and_reloads_the_full_volume_matrix(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    with (
        contextmanager(serve)(tmp_path, fixtures=True, fixture_owner=7) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        volume = page.get_by_label("Hide high-volume artists")
        threshold = page.get_by_label("High-volume threshold")
        sound = page.get_by_label("Play sound in artwork details")
        updates = page.get_by_label("Check for application updates automatically")
        save = page.get_by_role("button", name="Save settings")
        expect(volume).to_be_checked()
        expect(sound).to_be_checked()
        expect(updates).to_be_checked()
        expect(threshold).to_have_value("50")
        assert threshold.locator("option").evaluate_all("items => items.map(o=>o.value)") == [
            "50",
            "100",
            "150",
            "200",
        ]
        shots = Path("artifacts/foundation/settings-matrix")
        shots.mkdir(parents=True, exist_ok=True)

        for limit in (None, 100, 150, 200, 50):
            if limit is None:
                volume.uncheck()
                expect(threshold).to_be_disabled()
            else:
                volume.check()
                threshold.select_option(str(limit))
            save.click()
            expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
            values = page.request.get(app.url + "/api/settings").json()["values"]
            assert values["hide_high_volume_creators"] is (limit is not None)
            assert values["high_volume_threshold"] == (limit or 50)
            assert values["detail_video_sound"] is True
            assert values["check_for_updates"] is True
            page.reload()
            expect(threshold).to_have_value(str(limit or 50))
            if limit is None:
                expect(volume).not_to_be_checked()
                expect(threshold).to_be_disabled()
            else:
                expect(volume).to_be_checked()
                expect(threshold).to_be_enabled()
            if limit in (None, 200):
                threshold.scroll_into_view_if_needed()
                page.screenshot(path=shots / f"{theme}-{width}-{limit or 'off'}.png")
        sound.uncheck()
        save.click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        page.reload()
        expect(sound).not_to_be_checked()
        expect(updates).to_be_checked()
        page.get_by_text("Check and install updates", exact=True).click()
        expect(
            page.get_by_text("Install and run a verified application package", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("button", name="Check now")).to_have_count(0)
        assert not errors
        browser.close()
