import hashlib
import io
import zipfile
from contextlib import contextmanager
from datetime import timedelta
from itertools import count
from pathlib import Path
from threading import Event
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.content_mirror import ContentMirror
from discovery_core.content_policy import ArtworkTags
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from gallery_fixture import DAY, sample_image
from playwright.sync_api import Route, expect, sync_playwright
from social_fixture import OWNER, credentials


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_gallery_append_retries_without_duplicates_or_reordering(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    morning = Window.on(DAY, "morning")
    older = Window.on(DAY - timedelta(days=1), "morning")
    archive.queue((morning,), ratings=(1, 2))
    with archive.write() as db:
        db.execute(
            "UPDATE feeds SET status='complete' WHERE day=? AND segment='morning'", (morning.day,)
        )
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    morning.start_ms + ident,
                    f"Artist {ident:02d}",
                    media_type="image",
                    rating=1,
                    availability="available",
                    thumbnail="https://image.civitai.com/fixture/asset/original=true/paging.png"
                    if ident == 13
                    else "https://image.civitai.com/fixture/paging.png",
                    reactions=100 - ident,
                ).columns("paging-fixture", 1)
                for ident in range(1, 41)
            ],
        )
        db.executemany(
            UPSERT,
            [
                Artwork(
                    41,
                    morning.start_ms + 41,
                    "Newly eligible",
                    41,
                    media_type="video",
                    rating=1,
                    availability="available",
                ).columns("paging-fixture", 1),
                Artwork(
                    42,
                    morning.start_ms + 42,
                    "Unlisted account",
                    42,
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("paging-fixture", 1),
                Artwork(
                    500,
                    older.start_ms + 1,
                    "Older day only",
                    media_type="image",
                    rating=1,
                    availability="available",
                ).columns("paging-fixture", 1),
                *[
                    Artwork(
                        ident,
                        morning.start_ms + ident,
                        "High volume",
                        43,
                        media_type="image",
                        rating=1,
                        availability="available",
                    ).columns("paging-fixture", 1)
                    for ident in range(100, 150)
                ],
            ],
        )

    tags_started = Event()
    release_tags = Event()

    def tags(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "civitai.red" and "tag.getVotableTags" in req.url.path
        tags_started.set()
        assert release_tags.wait(timeout=8)
        return httpx.Response(200, json=[{"result": {"data": {"json": []}}}])

    owner = [OWNER]
    mirror = ContentMirror(tmp_path, SocialGateway(credentials, httpx.MockTransport(tags)))
    mirror.import_snapshot(
        OWNER,
        lambda: True,
        lambda: {
            "__v": 2,
            "hiddenUsers": [{"id": 42, "username": "Unlisted account"}],
            "blockedUsers": [],
            "blockedByUsers": [],
            "hiddenImages": [],
            "hiddenImagesImplicit": [],
            "hiddenTags": [{"id": 601, "name": "Filtered Topic"}],
        },
    )
    assert mirror.rules is not None
    mirror.accept_tags(
        OWNER,
        mirror.rules.generation,
        dict.fromkeys([*range(1, 41), *range(100, 150), 500], ArtworkTags()),
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            content=mirror,
        )

    media_reads: list[str] = []

    def media(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "image.civitai.com" and "authorization" not in req.headers
        media_reads.append(req.url.path)
        if "/asset/" in req.url.path and "/original=true/" not in req.url.path:
            return httpx.Response(404)
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as bundle:
        bundle.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    payload = package.getvalue()
    # Model an unhurried browsing session while Chromium drives several pages in seconds.
    media_seconds = count(step=2.0)
    with (
        mirror.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=lambda: owner[0],
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media), clock=lambda: next(media_seconds)),
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            content=mirror,
        ) as app,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
            locale="en-US",
            color_scheme=theme,
            has_touch=width == 768,
        )
        errors: list[str] = []
        HTTP_errors: list[tuple[str, int]] = []
        failed: list[tuple[str, str | None]] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "console",
            lambda msg: (
                errors.append(msg.text)
                if msg.type == "error" and not msg.text.startswith("Failed to load resource:")
                else None
            ),
        )
        page.on(
            "response",
            lambda reply: (
                HTTP_errors.append((reply.url, reply.status)) if reply.status >= 400 else None
            ),
        )
        page.on("requestfailed", lambda req: failed.append((req.url, req.failure)))
        page.goto(app.url)
        page.get_by_role("button", name="App Manager", exact=True).click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        cards = page.locator(".artist-card")
        expect(cards).to_have_count(12)
        expect(page.get_by_text("40 artists · 40 images · showing 12", exact=False)).to_be_visible()
        expect(
            page.get_by_text(
                "1 hidden by Civitai controls. 1 awaiting tag checks. 1 hidden by Gallery preferences.",
                exact=False,
            )
        ).to_be_visible()
        scope = {"app_id": "daily-gallery", "day": DAY.isoformat(), "segment": "morning"}
        first = page.request.get(
            f"{app.url}/api/app-gallery", params={**scope, "preserve_order": "true"}
        ).json()
        assert (
            "archiveOrder" not in first
            and "_policyAtStart" not in first
            and len(first["cards"]) == 12
        )
        pin = {**scope, "offset": "12", "page_order": first["pageOrder"]}
        for change in ({"media_filter": "video"}, {"model": "SDXL"}, {"day": older.day}):
            assert (
                page.request.get(f"{app.url}/api/app-gallery", params={**pin, **change}).status
                == 409
            )
        held: list[Route] = []
        offsets: list[str] = []

        def wire(route: Route) -> None:
            offset = httpx.URL(route.request.url).params["offset"]
            offsets.append(offset)
            if offset == "12" and not held:
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/app-gallery?*", wire)
        more = page.get_by_role("button", name="Load more artists")
        page.evaluate("window.startCard = document.querySelector('.artist-card')")
        more.scroll_into_view_if_needed()
        assert not offsets
        page.evaluate("window.scrollBy(0,-100)")
        page.mouse.move(width / 2, height - 90)
        with page.expect_request(lambda request: "offset=12" in request.url):
            page.mouse.wheel(0, 140)
        expect(page.get_by_text("Loading more artists…")).to_be_visible()
        assert len(held) == 1 and offsets == ["12"]
        page.mouse.wheel(0, 400)
        held[0].fulfill(
            status=503,
            json={"detail": "This page could not be loaded. Existing artwork is unchanged."},
        )
        retry = page.get_by_role("button", name="Retry loading artists")
        expect(retry).to_be_visible()
        assert offsets == ["12"]
        expect(cards).to_have_count(12)
        art = Path("artifacts/foundation/gallery-continuation")
        art.mkdir(parents=True, exist_ok=True)
        (art / "fixture-cover.png").write_bytes(sample_image())
        page.screenshot(path=art / f"retry-{theme}-{width}.png")
        with archive.write() as db:
            db.execute("UPDATE metadata SET reactions=9000 WHERE id=38")
        retry.click()
        expect(cards).to_have_count(24)
        assert page.evaluate("window.startCard === document.querySelector('.artist-card')")
        assert offsets == ["12", "12"]
        recover = cards.nth(12).locator("img").first
        cards.nth(12).scroll_into_view_if_needed()
        expect(recover).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('.artist-card')[12].querySelector('img').naturalWidth > 0"
        )
        assert any("/asset/" in path and "/original=true/" not in path for path in media_reads)
        assert any("/asset/original=true/" in path for path in media_reads)

        page.get_by_role("button", name="Check artwork tags").click()
        assert tags_started.wait(timeout=4)
        expect(page.get_by_text("Checking artwork tags before showing previews.")).to_be_visible()
        release_tags.set()
        expect(page.get_by_text("Tag checks finished.", exact=False)).to_be_visible()
        assert page.evaluate("window.startCard === document.querySelector('.artist-card')")
        expect(cards).to_have_count(24)
        expect(
            page.get_by_text("Totals are from the start of this view.", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Load more artists").click()
        expect(cards).to_have_count(36)
        page.get_by_role("button", name="Load more artists").click()
        expect(cards).to_have_count(40)
        completion = page.get_by_text("You’re caught up for this view.")
        expect(completion).to_be_visible()
        completion.scroll_into_view_if_needed()
        final_preview = cards.last.locator(".artist-preview img[data-loaded=true]")
        expect(final_preview).to_be_visible()
        expect(page.get_by_text("40 artists · 40 images · showing 40", exact=False)).to_be_visible()
        names = cards.locator(".artist-stage strong")
        expect(names).to_have_text([f"Artist {index:02d}" for index in range(1, 41)])
        assert offsets == ["12", "12", "24", "36"] and not errors
        page.screenshot(path=art / f"append-{theme}-{width}.png")

        page.get_by_role("button", name="Show artists").click()
        expect(
            page.get_by_text("41 artists · 40 images · 1 video · showing 12", exact=False)
        ).to_be_visible()
        assert "Newly eligible" not in cards.locator(".artist-stage strong").all_text_contents()
        assert cards.locator(".artist-stage strong").first.text_content() == "Artist 38"
        page.screenshot(path=art / f"refreshed-summary-{theme}-{width}.png")

        # A retired offset must not mount or request covers after the user selects another date.
        page.unroute("**/api/app-gallery?*", wire)
        retired: list[Route] = []

        def hold_previous(route: Route) -> None:
            if httpx.URL(route.request.url).params["offset"] == "12":
                retired.append(route)
            else:
                route.continue_()

        page.route("**/api/app-gallery?*", hold_previous)
        page.get_by_role("button", name="Load more artists").click()
        expect(page.get_by_text("Loading more artists…")).to_be_visible()
        page.get_by_label("Archive date").fill(older.day)
        with page.expect_event("requestfailed", predicate=lambda req: "offset=12" in req.url):
            page.get_by_role("button", name="Show artists").click()
        expect(cards.locator(".artist-stage strong")).to_have_text(["Older day only"])
        assert len(retired) == 1
        retired[0].abort()
        owner[0] = OWNER + 1
        assert page.request.get(f"{app.url}/api/app-gallery", params=pin).status == 409
        owner[0] = OWNER
        assert mirror.rules is not None
        mirror.accept_tags(OWNER, mirror.rules.generation, {13: ArtworkTags(ids=frozenset({601}))})
        narrowed = page.request.get(f"{app.url}/api/app-gallery", params=pin).json()
        assert narrowed["countsAtStart"] and narrowed["pageOrder"] == first["pageOrder"]
        assert [card["id"] for card in narrowed["cards"]] == list(range(14, 25))
        assert "archiveOrder" not in narrowed and "Unlisted account" not in str(narrowed)

        page.get_by_role("button", name="Account menu").click()
        with page.expect_request_finished(
            lambda req: req.url == f"{app.url}/api/content-controls" and req.method == "GET"
        ):
            page.get_by_role("button", name="Settings", exact=True).click()
        limit = page.get_by_label("High-volume threshold")
        hide_volume = page.get_by_label("Hide high-volume artists")
        expect(hide_volume).to_be_checked()
        expect(limit).to_have_value("50")
        hide_volume.uncheck()
        expect(limit).to_be_disabled()
        hide_volume.check()
        limit.select_option("100")
        with page.expect_response(
            lambda response: (
                response.url == f"{app.url}/api/content-controls"
                and response.request.method == "GET"
            )
        ) as refreshed:
            page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.")).to_be_visible()
        assert refreshed.value.ok
        refreshed.value.finished()
        assert page.request.get(f"{app.url}/api/app-gallery", params=pin).status == 409
        active = page.request.get(
            f"{app.url}/api/app-gallery", params={**scope, "preserve_order": "true"}
        ).json()
        assert active["counts"]["preferenceHidden"] == 0 and active["counts"]["images"] == 89
        page.reload()
        expect(page.get_by_label("High-volume threshold")).to_have_value("100")
        limit.scroll_into_view_if_needed()
        page.screenshot(path=art / f"volume-setting-{theme}-{width}.png")
        for url, reason in failed:
            request = httpx.URL(url)
            assert reason == "net::ERR_ABORTED", (request.path, reason)
            if request.path == "/api/app-gallery":
                continue
            # The shared deck cancels its in-flight cover when the old result
            # set is retired. Do not allow failures on the replacement window.
            assert request.path == "/api/app-media"
            assert request.params["app_id"] == "daily-gallery"
            assert request.params["day"] == morning.day
            assert request.params["cover"] == "true"
            assert int(request.params["artwork"]) in range(1, 41)
        assert sorted(status for _, status in HTTP_errors) == [503], HTTP_errors
        assert not errors
        browser.close()
