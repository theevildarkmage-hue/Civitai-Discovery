import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.artist_hiding import ArtistHiding
from discovery_core.content_mirror import ContentMirror
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import DAY, gallery_fixture, sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, envelope

ARTIST = 541


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_confirmed_artist_hide_changes_the_mirror_and_gallery(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET creator_id=? WHERE id IN (1,2)", (ARTIST,))
    provider_returns_hidden = False
    hidden = False
    extra_profile_id = 0
    granted = False
    revoke_on_control_read = False
    mutations: list[object] = []
    checks: list[str] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal granted, hidden
        procedure = request.url.path.rsplit("/", 1)[-1]
        checks.append(procedure)
        if procedure == "user.getCreator":
            params = json.loads(request.url.params["input"])
            assert params["0"]["json"]["username"].casefold() == "dailytotal"
            assert request.headers["authorization"] == "Bearer test-read-artist"
            return httpx.Response(
                200,
                json=[envelope({"id": ARTIST + extra_profile_id, "username": "DailyTotal"}).json()],
            )
        if procedure == "hiddenPreferences.getHidden":
            assert request.headers["authorization"] == "Bearer test-read-artist"
            if revoke_on_control_read:
                granted = False
            return envelope(
                {
                    "hiddenUsers": [{"id": ARTIST, "username": "DailyTotal", "hidden": True}]
                    if hidden
                    else [],
                    "blockedUsers": [],
                    "blockedByUsers": [],
                    "hiddenTags": [],
                    "hiddenImages": [],
                }
            )
        assert procedure == "hiddenPreferences.toggleHidden" and request.method == "POST"
        assert request.headers["authorization"] == "Bearer test-hide-artist"
        mutations.append(json.loads(request.content)["json"])
        if provider_returns_hidden:
            hidden = True
        return envelope({"success": True})

    route = httpx.MockTransport(upstream)
    content = ContentMirror(tmp_path, SocialGateway(lambda: (OWNER, "test-read-artist"), route))
    actions = ArtistHiding(
        content,
        lambda owner: (owner, "test-hide-artist") if granted and owner == OWNER else None,
        route,
    )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com"
        assert "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            artist_hiding=actions,
            content=content,
        )

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    package = payload.getvalue()
    with (
        content.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_user_grant=lambda: granted,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            color_scheme="dark" if width == 1440 else "light",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        manager = page.get_by_role("navigation").get_by_role("button", name="App Manager")
        manager.click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "gallery.cadapp", "mimeType": "application/zip", "buffer": package}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(package).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Hide an artist on Civitai only when you confirm", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        artist = page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        more = page.get_by_label("More actions for DailyTotal")
        dialog = page.get_by_role("dialog", name="Hide this artist")
        confirm = dialog.get_by_role("button", name="Hide artist on Civitai")
        target = Path("artifacts/foundation/artist-hiding")
        target.mkdir(parents=True, exist_ok=True)

        def open_hide() -> None:
            more.click()
            page.get_by_role("button", name="Hide this artist").click()
            expect(dialog.get_by_text("You can undo this", exact=False)).to_be_visible()

        open_hide()
        page.screenshot(path=target / f"confirm-{width}.png")
        dialog.get_by_role("button", name="Cancel").click()
        expect(more).to_be_focused()
        assert not checks
        open_hide()
        confirm.click()
        expect(dialog.get_by_role("status")).to_contain_text("Sign out and back in")
        assert not checks
        page.keyboard.press("Escape")

        scoped: dict[str, str | float | bool] = {
            "app_id": "daily-gallery",
            "day": DAY.isoformat(),
            "artwork": "2",
        }
        protected = f"{app.url}/api/app-hide-artist"
        assert page.request.put(protected, params=scoped, data={"confirmed": True}).status == 403
        injected = page.request.put(
            protected,
            params=scoped,
            headers={**app.headers, "Origin": app.url},
            data={"confirmed": True, "creator": ARTIST + 1},
        )
        assert injected.status == 422
        assert not checks

        granted = True
        extra_profile_id = 1
        open_hide()
        confirm.click()
        expect(dialog.get_by_role("status")).to_have_text(
            "The artist identity could not be verified."
        )
        assert not mutations
        page.keyboard.press("Escape")
        extra_profile_id = 0
        revoke_on_control_read = True
        open_hide()
        confirm.click()
        expect(dialog.get_by_role("status")).to_contain_text("changes are no longer allowed")
        assert not mutations
        assert not content.rules_path.exists()
        page.keyboard.press("Escape")
        revoke_on_control_read = False
        granted = True
        open_hide()
        confirm.click()
        expect(dialog.get_by_role("status")).to_contain_text("Could not confirm the hide")
        assert len(mutations) == 1
        assert not content.rules_path.exists()
        expect(artist).to_be_visible()
        page.screenshot(path=target / f"uncertain-{width}.png")
        page.keyboard.press("Escape")
        provider_returns_hidden = True
        open_hide()
        confirm.click()
        expect(dialog).to_have_count(0)
        expect(artist).to_have_count(0)
        expect(
            page.get_by_role("button", name="Open artwork by SingleHit", exact=True)
        ).to_be_visible()
        assert (
            mutations
            == [
                {"kind": "user", "data": [{"id": ARTIST, "username": "DailyTotal"}], "hidden": True}
            ]
            * 2
        )
        assert content.rules_path.is_file()
        denied = page.request.get(
            f"{app.url}/api/app-media",
            params={"app_id": "daily-gallery", "day": DAY.isoformat(), "artwork": "1"},
        )
        assert denied.status == 404
        page.reload()
        expect(
            page.get_by_role("button", name="Open artwork by SingleHit", exact=True)
        ).to_be_visible()
        expect(artist).to_have_count(0)
        page.screenshot(path=target / f"filtered-{width}.png")
        assert not errors
        browser.close()
