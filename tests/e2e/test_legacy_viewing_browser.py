import hashlib
import io
import sqlite3
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.content_mirror import ContentMirror
from discovery_core.data_http import DataServices
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_seen import SeenStore
from discovery_core.legacy_cache import LegacyCacheTransfer
from discovery_core.legacy_preferences import LegacyPreferenceTransfer
from discovery_core.legacy_seen import LegacySeenTransfer
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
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
    legacy = tmp_path / "v3"
    legacy.mkdir()
    source = legacy / "taste.sqlite3"
    old_settings = legacy / "settings.json"
    old_settings.write_text(
        '{"detailVideoSound":false,"dimSeenCards":false,"autoCapture":true,"mediaType":"video"}',
        encoding="utf-8",
    )
    owner = [37]
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE sync_state(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("INSERT INTO sync_state VALUES('account_id','37')")
        db.executescript("""
          INSERT INTO sync_state VALUES('hidden_imported_at','2026-01-01T01:00:00Z');
          CREATE TABLE creator_followers(creator_id INTEGER, follower_count INTEGER, fetched_at TEXT);
          INSERT INTO creator_followers VALUES(75,91,'2026-01-01T01:00:00Z');
          CREATE TABLE hidden_creators(creator_id INTEGER,username_key TEXT);
          INSERT INTO hidden_creators VALUES(75,'Synthetic hidden creator');
          CREATE TABLE hidden_images(image_id INTEGER);
          INSERT INTO hidden_images VALUES(501);
          CREATE TABLE hidden_tags(tag_id INTEGER,tag_name TEXT);
          INSERT INTO hidden_tags VALUES(33,'Synthetic tag');
        """)
        db.execute(
            "CREATE TABLE seen_creators(day TEXT,username_key TEXT,seen_at TEXT,tracking_version INTEGER)"
        )
        db.executemany(
            "INSERT INTO seen_creators VALUES (?,?,?,?)",
            [(DAY.isoformat(), "DailyTotal", "", 2), (DAY.isoformat(), "Wrong observer", "", 1)],
        )
    original = source.read_bytes()
    saved_old_settings = old_settings.read_bytes()
    root = tmp_path / "owned"
    root.mkdir()
    archive = gallery_fixture(root)
    saved_archive = archive.overview()
    target = SeenStore(root / "gallery-seen.sqlite")
    target.mark(owner[0], DAY, ["Existing Creator"])
    transfer = LegacySeenTransfer(source, target)
    settings = SettingsStore(root / "settings.json")
    counts = FollowerCounts(root / "followers.sqlite")
    mirror = ContentMirror(root, SocialGateway(lambda: None))
    data = DataServices(root, settings, lambda: None)
    archive_package = io.BytesIO()
    with zipfile.ZipFile(archive_package, "w") as package:
        package.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = archive_package.getvalue()

    def modules(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            root,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            seen=target,
            content=mirror,
        )

    with (
        contextmanager(serve)(
            root,
            fixtures=True,
            fixture_owner=lambda: owner[0],
            data=data,
            legacy_viewing=transfer,
            legacy_preferences=LegacyPreferenceTransfer(legacy, settings),
            legacy_caches=LegacyCacheTransfer(legacy, counts, mirror),
            content=mirror,
            module_factory=modules,
            package_factory=lambda registry: PackageManager(root, registry),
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
        page.get_by_role("button", name="Preview preferences").click()
        pref_status = page.locator("#legacy-preferences-status")
        expect(pref_status).to_contain_text("Nothing has been saved")
        expect(
            page.get_by_role("checkbox", name="Resume the old automatic collection schedule")
        ).not_to_be_checked()
        page.get_by_role("button", name="Import preferences").click()
        confirm_prefs = page.get_by_role("dialog", name="Import the v3 preferences?")
        confirm_prefs.get_by_role("button", name="Import choices").click()
        expect(pref_status).to_have_text("The v3 preferences were imported.")
        assert (
            not settings.read().core.collection_auto and not settings.read().core.detail_video_sound
        )
        assert settings.read().gallery_media == {"daily-gallery": "video"}
        assert settings.read().gallery_viewed_default == "show"
        page.get_by_role("button", name="Preview cached data").click()
        caches = page.locator("#legacy-caches-status")
        expect(caches).to_contain_text("1 follower counts")
        page.get_by_role("button", name="Keep cached follower counts").click()
        page.get_by_role("dialog", name="Keep the v3 follower counts?").get_by_role(
            "button", name="Keep cache"
        ).click()
        expect(caches).to_contain_text("Kept 1 new cached follower counts")
        assert counts.lookup(37, [75])[75].count == 91
        page.get_by_role("button", name="Keep cached exclusions").click()
        page.get_by_role("dialog", name="Keep the v3 cached exclusions?").get_by_role(
            "button", name="Keep cache"
        ).click()
        expect(caches).to_contain_text("kept as stale restrictions")
        assert mirror.status(37)["importState"] == "stale"
        shots = Path("artifacts/foundation/legacy-viewing-browser")
        shots.mkdir(parents=True, exist_ok=True)
        status.scroll_into_view_if_needed()
        page.screenshot(path=shots / f"merged-{theme}-{width}.png")
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(page.get_by_label("Previously viewed artwork")).to_have_value("show")
        expect(page.get_by_label("Media type")).to_have_value("video")
        page.screenshot(path=shots / f"applied-gallery-{theme}-{width}.png")
        assert not browser_errors
        browser.close()
    assert source.read_bytes() == original
    assert old_settings.read_bytes() == saved_old_settings
    assert archive.overview() == saved_archive
