import json
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.follower_counts import FollowerCounts
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.recommendation_tags import RecommendationTags
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from playwright.sync_api import expect, sync_playwright
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import OWNER, credentials


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_gallery_retry_keeps_cached_tags_and_distinguishes_missing_from_failure(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    calls: list[tuple[int, ...]] = []
    outage = [True]
    now = [100.0]

    def transport(request: httpx.Request) -> httpx.Response:
        if "tag.getVotableTags" not in request.url.path:
            return recommendation_provider(request)
        batches = json.loads(request.url.params["input"])
        ids = tuple(row["json"]["id"] for row in batches.values())
        calls.append(ids)
        if len(calls) == 1:
            result = recommendation_provider(request).json()
            result[-1] = {
                "error": {
                    "json": {
                        "data": {
                            "code": "NOT_FOUND",
                            "path": "tag.getVotableTags",
                            "httpStatus": 404,
                        }
                    }
                }
            }
            return httpx.Response(404, json=result)
        if outage[0]:
            return httpx.Response(503)
        return recommendation_provider(request)

    manifest = tmp_path / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())
    gateway = SocialGateway(credentials, httpx.MockTransport(transport))
    personal = SocialSnapshots(tmp_path / "social.json", gateway, lambda: now[0])
    counts = FollowerCounts(tmp_path / "followers.sqlite", lambda: now[0])
    tags = RecommendationTags(tmp_path / "ranking-tags.sqlite", lambda: now[0])
    recommend = Recommendations(archive, gateway, counts, lambda: now[0], tags=tags)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            archive,
            personal,
            recommend,
        )

    shots = Path("artifacts/foundation/tag-preparation")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        personal.running(),
        recommend.running(),
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        failures: list[str] = []
        page.on("pageerror", lambda error: failures.append(error.message))
        page.clock.install()
        page.goto(app.url)
        nav = page.get_by_role("navigation", name="Workspace")
        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        page.get_by_label("Gallery view").select_option("for-you")
        page.get_by_role("button", name="Import follows and reactions").click()
        start = page.get_by_role("button", name="Prepare recommendations", exact=True)
        expect(start).to_be_enabled()
        start.click()
        expect(
            page.get_by_text("Recommendations could not be prepared.", exact=False)
        ).to_be_visible()
        expect(
            page.get_by_text("11 of 17 creator previews analyzed. 1 unavailable, 5 remaining.")
        ).to_be_visible()
        page.screenshot(path=shots / f"retry-{theme}-{width}.png")
        assert len(calls) == 2 and len(calls[0]) == 12
        assert (
            RecommendationTags(tags.path, lambda: now[0]).lookup(OWNER, calls[0])[calls[0][-1]]
            is None
        )
        assert not tags.lookup(OWNER, calls[1])

        outage[0] = False
        now[0] += 16
        retry = page.get_by_role("button", name="Retry tag preparation", exact=True)
        expect(retry).to_be_disabled()
        page.clock.fast_forward(16_500)
        expect(retry).to_be_enabled(timeout=6_000)
        retry.click()
        expect(
            page.get_by_text("16 of 17 creator previews analyzed. 1 unavailable, 0 remaining.")
        ).to_be_visible()
        expect(
            page.get_by_role("button", name="Open artwork by SingleHit")
        ).to_have_accessible_description(
            "Similar to your work. Shared creative signals: luminous · Matches your taste: luminous · Uses a model found in 100% of your uploaded work · New to you"
        )
        page.screenshot(path=shots / f"resumed-{theme}-{width}.png")
        assert len(calls) == 3 and calls[2] == calls[1]
        assert not failures
        browser.close()

    # Reopen core services from disk. A fresh browser can recalculate its plan,
    # but neither the analyzed results nor the still-current negative are fetched again.
    tags = RecommendationTags(tags.path, lambda: now[0])
    personal = SocialSnapshots(tmp_path / "social.json", gateway, lambda: now[0])
    recommend = Recommendations(archive, gateway, counts, lambda: now[0], tags=tags)
    with (
        recommend.running(),
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role(
            "button", name="Daily Gallery", exact=True
        ).click()
        page.get_by_label("Gallery view").select_option("for-you")
        page.get_by_role("button", name="Prepare recommendations", exact=True).click()
        expect(
            page.get_by_text("16 of 17 creator previews analyzed. 1 unavailable, 0 remaining.")
        ).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by SingleHit")).to_be_visible()
        assert len(calls) == 3
        page.screenshot(path=shots / f"reopened-{theme}-{width}.png")
        browser.close()
