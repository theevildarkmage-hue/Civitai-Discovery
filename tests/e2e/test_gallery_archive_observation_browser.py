import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.card_metadata import CardMetadata
from discovery_core.follower_counts import FollowerCounts
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_daily_hydration_persists_verified_counts_without_extra_fetches(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
        db.execute("UPDATE metadata SET creator_id=641 WHERE id=3")
    upstream_reads: list[tuple[int, ...]] = []
    provider_up = True

    def upstream(request: httpx.Request) -> httpx.Response:
        operation = request.url.path.rsplit("/", 1)[-1].split(",")[0]
        raw = [item["json"] for item in json.loads(request.url.params["input"]).values()]
        if operation == "user.getCreator":
            return httpx.Response(200, json=[envelope(None).json() for _ in raw])
        assert operation == "image.get"
        ids = tuple(item["id"] for item in raw)
        upstream_reads.append(ids)
        if not provider_up:
            return httpx.Response(503)
        values = [
            {
                "id": ident,
                "availability": "Public",
                "ingestion": "Scanned",
                "nsfwLevel": 1,
                "user": {"username": "SingleHit", "id": 641},
                "baseModel": ["Pony", "SDXL 1.0"],
                "stats": {
                    "likeCountAllTime": 188,
                    "heartCountAllTime": 22,
                    "cryCountAllTime": 0,
                    "laughCountAllTime": 0,
                },
                "hash": "an-owner-verified-fixture",
                "reactions": ["Like"],
            }
            if ident == 3
            else {"id": ident, "reactions": []}
            for ident in ids
        ]
        return httpx.Response(200, json=[envelope(item).json() for item in values])

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            card_metadata=CardMetadata(
                SocialGateway(credentials, httpx.MockTransport(upstream)),
                FollowerCounts(tmp_path / "followers.sqlite"),
            ),
        )

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = data.getvalue()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch()
        page = browser.new_page(
            extra_http_headers=app.headers,
            viewport={"width": width, "height": height},
            color_scheme=theme,
        )
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(err.message))
        page.goto(app.url)
        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        with page.expect_response(
            lambda result: "/api/app-gallery-decorations?" in result.url
        ) as group:
            page.get_by_role("button", name="Open Daily Gallery").click()
        assert group.value.ok
        first = page.locator(".artist-card").first
        expect(first.get_by_role("button", name="Open artwork by NewestTie")).to_be_visible()
        assert len(upstream_reads) == 1 and 3 in upstream_reads[0] and len(upstream_reads[0]) == 12
        with archive.connection() as db:
            row = db.execute(
                "SELECT reactions,base_model,visual_hash FROM metadata WHERE id=3"
            ).fetchone()
            assert tuple(row) == (210, "Pony | SDXL 1.0", "an-owner-verified-fixture")
        provider_up = False
        page.reload()
        expect(first.get_by_role("button", name="Open artwork by SingleHit")).to_be_visible()
        expect(page.get_by_label("Archive date")).to_have_value(DAY.isoformat())
        page.get_by_role("button", name="Filters", exact=True).click()
        page.get_by_label("Generation model").select_option("Pony")
        expect(page.locator(".artist-card")).to_have_count(1)
        expect(first.get_by_role("button", name="Open artwork by SingleHit")).to_be_visible()
        assert page.locator(".gallery-controls").evaluate(
            """form => Math.abs(form.querySelector('button[type=submit]').getBoundingClientRect().bottom - form.querySelector('.sdk-artwork-appearance > summary').getBoundingClientRect().bottom) <= 1"""
        )
        assert page.locator(".gallery-toolbar").evaluate("""toolbar => {
            const controls = toolbar.querySelectorAll(
                ':scope > label select, input[type=date], :scope > button, summary'
            );
            const bounds = [...controls].map(control => control.getBoundingClientRect());
            return bounds.every((box, index) => index === 0 || bounds[index - 1].right <= box.left);
        }""")
        evidence = Path("artifacts/foundation/archive-metadata")
        evidence.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=evidence / f"retained-filter-{theme}-{width}.png")
        first.screenshot(path=evidence / f"retained-card-{theme}-{width}.png")
        assert not errors
        browser.close()
