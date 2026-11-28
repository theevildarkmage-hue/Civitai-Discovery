import json
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.recommendation_tags import RecommendationTags
from discovery_core.recommendations import MAX_WIRE_COVERS, Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import DAY, gallery_fixture, sample_image
from playwright.sync_api import Response, Route, expect, sync_playwright
from recommendation_fixture import recommendation_provider
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(
    ("width", "height", "theme", "seen_first"),
    [
        (1440, 900, "dark", False),
        (768, 1024, "light", False),
        (1440, 900, "dark", True),
    ],
)
def test_emerging_can_include_a_cached_creator_after_the_lookup_budget(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
    seen_first: bool,
) -> None:
    exercise_emerging_lane(tmp_path, width, height, theme, seen_first)


def test_emerging_recovers_a_failed_activity_status_read_without_replaying_import(
    tmp_path: Path,
) -> None:
    exercise_emerging_lane(tmp_path, 768, 1024, "light", seen_first=False, lost_activity="GET")


def test_emerging_recovers_a_lost_import_reply_without_replaying_import(tmp_path: Path) -> None:
    exercise_emerging_lane(tmp_path, 768, 1024, "light", seen_first=False, lost_activity="PUT")


def exercise_emerging_lane(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
    seen_first: bool,
    *,
    lost_activity: Literal["GET", "PUT"] | None = None,
) -> None:
    first, last = 3000, 3104
    path = Path("tests/fixtures/legacy-large-lane-order.json")
    legacy = json.loads(path.read_text(encoding="utf-8"))
    archive = gallery_fixture(tmp_path)
    start = Window.on(DAY, "morning").start_ms
    names = {i: f"SampleCreator{i}" for i in range(first, last + 1)}
    with archive.write() as db:
        db.execute("DELETE FROM metadata")
        db.executemany(
            UPSERT,
            [
                Artwork(
                    i,
                    start + i,
                    name,
                    creator_id=i,
                    media_type="image",
                    rating=1,
                    thumbnail=f"https://image.civitai.com/fixture/{i}.png",
                    availability="available",
                    reactions=last - i + 1,
                ).columns("synthetic", 1)
                for i, name in names.items()
            ],
        )
    manifest = tmp_path / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())
    observations: list[int] = []

    def transport(request: httpx.Request) -> httpx.Response:
        if "user.getCreator" not in request.url.path:
            return recommendation_provider(request)
        requests = json.loads(request.url.params["input"])
        ids = [row["json"]["id"] for row in requests.values()]
        assert 0 < len(ids) <= 12
        observations.extend(ids)
        return httpx.Response(
            200,
            json=[
                envelope(
                    {"id": i, "stats": {"followerCountAllTime": 800 if i == last - 1 else 1000}}
                ).json()
                for i in ids
            ],
        )

    gateway = SocialGateway(credentials, httpx.MockTransport(transport))

    def preview(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    personal = SocialSnapshots(tmp_path / "social.json", gateway)
    counts = FollowerCounts(tmp_path / "followers.sqlite")
    counts.record(OWNER, [(last, names[last], 0)], counts.clock())
    counts.record(OWNER + 1, [(first, names[first], 3)], counts.clock())
    tags = RecommendationTags(tmp_path / "recommendation-tags.sqlite")
    for offset in range(first, last + 1, 12):
        assert tags.record(
            OWNER,
            tags.generation(OWNER),
            {i: frozenset() for i in range(offset, min(last + 1, offset + 12))},
        )
    gallery = ArchiveGallery(archive)
    now = [1000.0]
    recommend = Recommendations(gallery, gateway, counts, lambda: now[0], tags=tags)
    seen = SeenStore(tmp_path / "seen.sqlite") if seen_first else None
    if seen is not None:
        assert seen.mark(OWNER, DAY, (names[last - 1],)) == 1

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            gallery,
            personal,
            recommend,
            seen=seen,
        )

    shots = Path("artifacts/foundation/rank-lanes/captures")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        personal.running(),
        recommend.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(preview)),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        activity_methods: list[str] = []
        activity_outages: list[int] = []
        injected_failures = 0
        personal_route = "**/api/app-gallery-personal?*"

        def activity_request(route: Route) -> None:
            nonlocal injected_failures
            method = route.request.method
            activity_methods.append(method)
            if method == lost_activity and injected_failures == 0:
                if method == "PUT":
                    # The real mutation was accepted. Only its acknowledgement is lost.
                    response = route.fetch(timeout=5_000)
                    assert response.ok and response.json()["refreshing"] is True
                injected_failures += 1
                route.fulfill(status=503, json={"detail": "temporary fixture outage"})
            else:
                route.continue_()

        def response_status(response: Response) -> None:
            status = response.status
            if status < 400:
                return
            if (
                lost_activity
                and status == 503
                and "/api/app-gallery-personal?" in response.url
                and response.request.method == lost_activity
            ):
                activity_outages.append(status)
            else:
                errors.append(str(status))

        page.on("pageerror", lambda error: errors.append(error.message))
        page.on("response", response_status)
        page.clock.install()
        page.goto(app.url)
        page.get_by_role("navigation", name="Workspace").get_by_role(
            "button", name="App Manager"
        ).click()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        page.get_by_label("Gallery view").select_option("emerging")
        if lost_activity:
            page.route(personal_route, activity_request)
        page.get_by_role("button", name="Import follows and reactions").click()
        prepare = page.get_by_role("button", name="Prepare recommendations", exact=True)
        if lost_activity:
            expect(prepare).to_be_enabled(timeout=12_000)
            assert injected_failures == 1 and activity_methods[0] == "PUT"
            assert activity_methods.count("GET") >= (2 if lost_activity == "GET" else 1)
        prepare.click()
        cards = page.locator(".gallery-card")
        expect(cards).to_have_count(1, timeout=12_000)
        assert (
            cards.evaluate_all(
                "cards => cards.map(card => card.getAttribute('aria-label').replace('Open artwork by ', '').replace(/, seen$/, '').toLowerCase())"
            )
            == legacy["cached"]
        )
        assert observations == list(range(first, first + MAX_WIRE_COVERS))
        expect(cards.first.locator("img")).to_have_js_property("complete", True)
        assert cards.first.locator("img").evaluate("img => img.naturalWidth") > 0
        name = f"{width}-activity-{lost_activity.lower()}" if lost_activity else str(width)
        page.screenshot(path=shots / f"cached-tail-{name}.png", full_page=True)
        refresh = page.get_by_role("button", name="Refresh recommendations", exact=True)
        expect(refresh).to_be_disabled()
        expect(
            page.get_by_text("Next preparation will be available in about 15 seconds.", exact=False)
        ).to_be_visible()
        now[0] += 16
        page.clock.fast_forward(16_500)
        expect(refresh).to_be_enabled()
        refresh.click()
        expect(cards).to_have_count(2, timeout=12_000)
        assert cards.evaluate_all(
            "cards => cards.map(card => card.getAttribute('aria-label').replace('Open artwork by ', '').replace(/, seen$/, '').toLowerCase())"
        ) == sorted(
            legacy["continued"], key=lambda name: seen_first and name == names[last - 1].casefold()
        )
        assert observations == list(range(first, last))
        if seen_first:
            expect(cards.last).to_have_accessible_name(f"Open artwork by {names[last - 1]}, seen")
        for preview_image in cards.locator("img").all():
            expect(preview_image).to_have_js_property("complete", True)
            assert preview_image.evaluate("img => img.naturalWidth") > 0
        assert not errors
        if lost_activity:
            assert activity_outages == [503]
            assert activity_methods.count("PUT") == 1
        page.screenshot(path=shots / f"continued-tail-{name}-{seen_first}.png", full_page=True)
        browser.close()
