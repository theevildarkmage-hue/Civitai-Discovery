import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
from conftest import serve
from discovery_core.data_http import DataServices
from discovery_core.gallery_seen import SeenStore
from discovery_core.legacy_seen import LegacySeenTransfer
from discovery_core.state import SettingsStore
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_storage_imports_only_matching_owner_reliable_viewing_history(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    source = tmp_path / "v3-taste.sqlite3"
    owner = [37]
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE sync_state(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("INSERT INTO sync_state VALUES('account_id','37')")
        db.execute(
            "CREATE TABLE seen_creators(day TEXT,username_key TEXT,seen_at TEXT,tracking_version INTEGER)"
        )
        db.executemany(
            "INSERT INTO seen_creators VALUES (?,?,?,?)",
            [(DAY.isoformat(), "DailyTotal", "", 2), (DAY.isoformat(), "Wrong observer", "", 1)],
        )
    original = source.read_bytes()
    root = tmp_path / "owned"
    root.mkdir()
    archive = gallery_fixture(root)
    saved_archive = archive.overview()
    target = SeenStore(root / "gallery-seen.sqlite")
    target.mark(owner[0], DAY, ["Existing Creator"])
    transfer = LegacySeenTransfer(source, target)
    data = DataServices(root, SettingsStore(root / "settings.json"), lambda: None)
    with (
        contextmanager(serve)(
            root, fixtures=True, fixture_owner=lambda: owner[0], data=data, legacy_viewing=transfer
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        browser_errors: list[str] = []
        page.on("pageerror", lambda error: browser_errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        preview = page.get_by_role("button", name="Preview viewing history")
        merge = page.get_by_role("button", name="Import viewing history")
        status = page.locator("#legacy-viewing-status")
        route = app.url + "/api/legacy-viewing"
        peer = browser.new_context()
        assert peer.request.get(route).status == 401
        peer.close()
        with page.expect_response(route) as prepared:
            preview.click()
        found = prepared.value.json()
        assert found["counts"] == {"creatorDays": 1, "unreliableRows": 1}
        assert set(found) == {"available", "phase", "counts", "ticket", "imported"}
        expect(status).to_contain_text("Eligible: 1 creator visit")
        assert target.names(37, DAY) == {"existing creator"}
        merge.click()
        dialog = page.get_by_role("dialog", name="Import the v3 viewing history?")
        dialog.get_by_role("button", name="Cancel").click()
        expect(merge).to_be_focused()
        assert target.names(37, DAY) == {"existing creator"}

        owner[0] = 38
        denied = page.request.put(
            route, headers={"Origin": app.url}, data={"action": "merge", "ticket": found["ticket"]}
        )
        assert denied.status == 409 and not target.names(38, DAY)
        owner[0] = 37
        merge.click()
        dialog.get_by_role("button", name="Import visits").click()
        expect(status).to_contain_text("Imported 1 creator visit")
        expect(preview).to_be_focused()
        assert target.names(37, DAY) == {"existing creator", "dailytotal"}
        assert not target.artwork(37, [1, 2])
        page.reload()
        expect(status).to_contain_text("Imported 1 creator visit")
        shots = Path("artifacts/foundation/legacy-viewing-browser")
        shots.mkdir(parents=True, exist_ok=True)
        status.scroll_into_view_if_needed()
        page.screenshot(path=shots / f"merged-{theme}-{width}.png")
        assert not browser_errors
        browser.close()
    assert source.read_bytes() == original
    assert archive.overview() == saved_archive
