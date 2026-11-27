import hashlib
import io
import json
import re
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Literal

import httpx
import pytest
from action_fixture import ActionProvider
from conftest import serve
from discovery_core.action_transport import ActionWire
from discovery_core.app_packages import PackageManager
from discovery_core.archive import LEVELS
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.card_metadata import CardMetadata
from discovery_core.comparison_baseline import ComparisonBaseline
from discovery_core.content_mirror import ContentMirror
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_actions import GalleryActions
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_reacted_tags import Observation, ProfileReactionTags
from discovery_core.profile_uploads import ProfileUploads, normalize_upload
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import PAGE_SIZE, SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from gallery_fixture import CDN, sample_image
from playwright.sync_api import expect, sync_playwright
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import OWNER, credentials, envelope, reacted_work


@pytest.mark.parametrize(
    ("width", "height", "history_mode"),
    [
        pytest.param(1440, 900, "sample", id="1440-900"),
        pytest.param(768, 1024, "sample", id="768-1024"),
        pytest.param(390, 844, "sample", id="390-844"),
        pytest.param(1440, 900, "saved", id="desktop-saved-history"),
        pytest.param(768, 1024, "saved", id="tablet-saved-history"),
        pytest.param(1440, 900, "cold", id="desktop-collect-history"),
        pytest.param(1440, 900, "labels", id="desktop-all-labels"),
        pytest.param(768, 1024, "labels", id="tablet-all-labels"),
    ],
)
def test_prepare_recommendations_and_open_emerging(
    tmp_path: Path,
    width: int,
    height: int,
    history_mode: Literal["sample", "saved", "cold", "labels"],
) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    with archive.archive.write() as database:
        database.execute("UPDATE metadata SET thumbnail=? WHERE id IN (3, 12)", (CDN,))
        database.execute(
            "UPDATE metadata SET creator='SingleHit', creator_id=702, rating=1, reactions=900 WHERE id=7"
        )
    legacy_order = json.loads(
        Path("tests/fixtures/legacy-lane-order.json").read_text(encoding="utf-8")
    )
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as output:
        output.writestr("app.json", Path("modules/daily-gallery/app.json").read_bytes())
    prebuilt = package.getvalue()
    calls: list[httpx.Request] = []
    decoration_reads: list[str] = []
    release = Event()
    preparation_started = False
    history_requests: list[tuple[str, int]] = []
    raw_reactions = [
        {**reacted_work(1000 + i), "tags": [{"name": "luminous"}] if i >= 198 else []}
        for i in range(205)
    ]
    raw_uploads: list[dict[str, object]] = [
        {
            "id": 2000 + i,
            "user": {"id": OWNER},
            "tags": [{"name": "luminous"}] if i < 30 else [],
            "modelVersionIds": [555] if i < 30 else [557],
        }
        for i in range(205)
    ]

    durable = history_mode in {"saved", "cold"}

    def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if preparation_started and durable and request.url.path.endswith("image.getInfinite"):
            listing = json.loads(request.url.params["input"])["json"]
            if "reactions" in listing or "userId" in listing:
                assert history_mode == "cold", "A completed local collection was read again."
                activity = "reactions" in listing
                rows = raw_reactions if activity else raw_uploads
                start = listing.get("cursor", 0)
                assert type(start) is int and listing["limit"] == (100 if activity else 50)
                end = start + listing["limit"]
                history_requests.append(("activity" if activity else "uploads", start))
                return envelope(
                    {"items": rows[start:end], "nextCursor": end if end < 205 else None}
                )
        if "user.getCreator" in request.url.path:
            assert release.wait(timeout=6)
        data = recommendation_provider(request)
        if history_mode == "labels" and "tag.getVotableTags" in request.url.path:
            traits = request.url.path.rsplit("/", 1)[-1].split(",")
            params, results = json.loads(request.url.params["input"]), data.json()
            for index, trait in enumerate(traits):
                if trait == "tag.getVotableTags" and params[str(index)]["json"]["id"] in (2, 5):
                    results[index]["result"]["data"]["json"] = [{"name": "luminous"}]
            return httpx.Response(data.status_code, json=results)
        return data

    def preview(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    def decorations(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.method == "GET"
        payload = json.loads(request.url.params["input"])
        if request.url.path.rsplit("/", 1)[-1].startswith("user.getCreator"):
            decoration_reads.extend(row["json"]["username"] for row in payload.values())
            profiles = [
                {"id": 702, "username": "SingleHit", "stats": {"followerCountAllTime": 999}}
                if row["json"]["username"] == "SingleHit"
                else None
                for row in payload.values()
            ]
        else:
            assert request.url.path.rsplit("/", 1)[-1].startswith("image.get")
            profiles = [{"id": row["json"]["id"], "reactions": []} for row in payload.values()]
        return httpx.Response(200, json=[envelope(item).json() for item in profiles])

    wire = SocialGateway(credentials, httpx.MockTransport(transport))
    personal = SocialSnapshots(tmp_path / "social-signals.json", wire)
    counts = FollowerCounts(tmp_path / "counts.sqlite")
    history = ProfileReactionTags(tmp_path / "rank-history.sqlite")
    uploads = ProfileUploads(tmp_path / "upload-history.sqlite")
    baseline = ComparisonBaseline(tmp_path / "comparison.sqlite")
    preparation_clock = [time.time()]
    recommend = Recommendations(
        archive,
        wire,
        counts,
        lambda: preparation_clock[0],
        history=history if durable else None,
        uploads=uploads if durable else None,
        baseline=baseline if durable else None,
    )
    metadata = CardMetadata(SocialGateway(credentials, httpx.MockTransport(decorations)), counts)
    content = ContentMirror(tmp_path, wire)
    content.accept_rating(OWNER, 7, 16)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            archive,
            personal,
            recommend,
            card_metadata=metadata,
            content=content,
            actions=GalleryActions(ActionWire(credentials, httpx.MockTransport(ActionProvider()))),
        )

    with (
        personal.running(),
        recommend.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(preview)),
        ) as app,
        httpx.Client(base_url=app.url, trust_env=False) as client,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="dark" if width == 1440 else "light",
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "response",
            lambda reply: errors.append(str(reply.status)) if reply.status >= 400 else None,
        )
        page.clock.install()
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "daily-gallery.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        expect(
            page.get_by_text("Prepare artist recommendations from read-only activity", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Enable Daily Gallery").click()
        page.get_by_role("button", name="Open Daily Gallery").click()
        expect(page.get_by_text("999 followers", exact=True)).to_be_visible()
        assert decoration_reads.count("SingleHit") == 1
        view = page.get_by_label("Gallery view")
        view.select_option("for-you")
        expect(page.get_by_role("heading", name="For You")).to_be_visible()
        expect(page.get_by_text("Import your follows and reactions", exact=False)).to_be_visible()
        assert not calls
        page.get_by_role("button", name="Import follows and reactions").click()
        expect(page.get_by_role("button", name="Prepare recommendations")).to_be_enabled()
        expect(page.get_by_text("Showing a preliminary order", exact=False)).to_be_visible()
        preliminary = page.locator(".gallery-card")
        expect(preliminary).to_have_count(12)
        first_visible = preliminary.first.get_attribute("aria-label")
        preliminary.first.evaluate("node => node.dataset.acceptanceMount = 'preliminary'")
        assert len(calls) == 2
        snapshot, _ = personal.read(OWNER)
        assert snapshot is not None
        active_ratings = app.services.settings.read().core.preview_ratings
        mask = sum(LEVELS[rating] for rating in active_ratings)
        if history_mode == "saved":
            reaction_scan = history.begin(OWNER, mask, snapshot.generation)
            upload_scan = uploads.begin(OWNER, mask)
            reactions = [
                Observation(
                    1000 + i,
                    frozenset({"Heart"}),
                    frozenset({"luminous"}) if i >= 198 else frozenset(),
                )
                for i in range(205)
            ]
            publications = [normalize_upload(row, OWNER, mask) for row in raw_uploads]
            for start in range(0, 205, PAGE_SIZE):
                end = start + PAGE_SIZE
                cursor = end if end < 205 else None
                reaction_scan = history.append(reaction_scan, reactions[start:end], cursor)
                upload_scan = uploads.append(upload_scan, publications[start:end], cursor)

        target = Path("artifacts/foundation/rank-lanes/small-corpus") / history_mode
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=target / f"pending-{width}.png", full_page=True)
        endpoint = "/api/app-gallery-recommendation?app_id=daily-gallery&view=for-you"
        assert client.get(endpoint).status_code == 401
        assert client.put(endpoint, headers={"Origin": app.url}).status_code == 401
        assert (
            client.put(
                endpoint, headers={**app.headers, "Origin": "https://elsewhere.invalid"}
            ).status_code
            == 403
        )
        preparation_started = True
        page.get_by_role("button", name="Prepare recommendations").click()
        expect(
            page.get_by_text("Preparing recommendations for this archive window.")
        ).to_be_visible()
        with page.expect_response(
            lambda response: (
                "/api/app-gallery-recommendation?" in response.url
                and response.request.method == "GET"
                and "view=for-you" in response.url
            ),
        ) as poll:
            expect(preliminary.first).to_have_attribute("data-acceptance-mount", "preliminary")
        progress = poll.value.json()
        assert progress["provisional"] is True and progress["refreshing"] is True
        assert "cards" not in progress and "counts" not in progress
        expect(preliminary.first).to_have_attribute("data-acceptance-mount", "preliminary")
        assert preliminary.first.get_attribute("aria-label") == first_visible
        release.set()
        # Measure backend completion and the browser's next scheduled status read
        # independently. A status poll just before the worker commits will
        # legitimately retain the preliminary view until the next poll.
        worker = recommend.worker
        assert worker is not None
        worker.join(timeout=5)
        assert not worker.is_alive(), "Recommendation preparation did not finish after release."
        expect(page.get_by_text("Some signals could not be matched.", exact=False)).to_be_visible()
        assert all(
            row["json"].get("id") != 702
            and row["json"].get("username", "").casefold() != "singlehit"
            for call in calls
            if "user.getCreator" in call.url.path
            for row in json.loads(call.url.params["input"]).values()
        )
        assert all(
            row["json"]["id"] != 7
            for call in calls
            if "tag.getVotableTags" in call.url.path or "image.getResources" in call.url.path
            for row in json.loads(call.url.params["input"]).values()
        )
        first = page.locator(".gallery-card").first
        expect(first).to_have_accessible_name("Open artwork by SingleHit")
        expect(first).to_have_accessible_description(re.compile("^Similar to your work"))
        footer = first.locator("../..").locator(".artist-footer")
        expect(footer.get_by_text("1 of 1 · image", exact=True)).to_be_visible()
        badge = first.get_by_text("Similar to your work")
        expect(badge).to_have_attribute("title", re.compile("Shared creative signals: luminous"))
        size = first.get_by_text("Emerging", exact=True)
        expect(size).to_have_attribute("title", "Fewer than 1,000 followers")
        eligible_1000 = page.get_by_role("button", name="Open artwork by DailyTotal", exact=True)
        expect(eligible_1000.get_by_text("1,000 followers", exact=True)).to_be_visible()
        expect(eligible_1000.get_by_text("Emerging", exact=True)).to_be_hidden()
        if history_mode == "labels":
            expect(eligible_1000.get_by_text("New match", exact=True)).to_have_attribute(
                "title", re.compile("Matches your taste: luminous.*New to you", re.DOTALL)
            )
            emerging = page.get_by_role("button", name="Open artwork by EveningCreator", exact=True)
            expect(emerging.get_by_text("Emerging match", exact=True)).to_have_attribute(
                "title", re.compile("Emerging creator · 0 followers")
            )
            expect(emerging.get_by_text("Emerging", exact=True)).to_be_visible()
            familiar = page.get_by_role("button", name="Open artwork by Extra 12", exact=True)
            expect(familiar.get_by_text("Familiar favorite", exact=True)).to_be_visible()
            unknown = page.get_by_role("button", name="Open artwork by NewestTie", exact=True)
            expect(unknown.get_by_text("Artwork", exact=True)).to_be_visible()
            expect(unknown.get_by_text("Emerging", exact=True)).to_be_hidden()
            page.screenshot(path=target / f"labels-{width}.png", full_page=True)
            carousel = eligible_1000.locator("..")
            carousel.get_by_role("button", name="Browse older artwork").click()
            expect(eligible_1000.get_by_text("New match", exact=True)).to_be_hidden()
            expect(eligible_1000.get_by_text("Artwork", exact=True)).to_be_visible()
            carousel.get_by_role("button", name="Browse newer artwork").click()
            expect(eligible_1000.get_by_text("New match", exact=True)).to_be_visible()
            assert not errors, errors
            browser.close()
            return
        if durable:
            expect(badge).to_have_attribute(
                "title", re.compile("Uses a model found in 15% of your uploaded work")
            )
            owner_taste = history.ranking_tally(OWNER, mask, snapshot.generation)
            assert owner_taste is not None and owner_taste.support["luminous"] == 7
            own_work = uploads.ranking_tally(OWNER, mask)
            assert own_work is not None and own_work.total == 205
            expect(badge).to_have_attribute("title", re.compile("Matches your taste: luminous"))
        assert history_requests == (
            [("activity", i) for i in (0, 100, 200)]
            + [("uploads", i) for i in (0, 50, 100, 150, 200)]
            if history_mode == "cold"
            else []
        )
        action = first.locator("..").get_by_role("button", name="Follow or react")
        expect(action).to_be_visible()
        badge_bounds, action_bounds = badge.bounding_box(), action.bounding_box()
        assert badge_bounds and action_bounds
        assert badge_bounds["y"] > action_bounds["y"] + action_bounds["height"]
        expect(page.locator(".gallery-card").nth(1)).to_have_accessible_name(
            "Open artwork by Extra 12"
        )
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.screenshot(path=target / f"for-you-{width}.png", full_page=True)
        first.locator("../..").screenshot(path=target / f"representative-{width}.png")
        first.click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Collection record 3", exact=False)).to_be_visible()
        page.keyboard.press("Escape")
        expect(first).to_be_focused()
        total_calls = len(calls)
        before_page = page.locator(".gallery-card").evaluate_all(
            "cards => cards.map(card => card.getAttribute('aria-label'))"
        )
        page.get_by_role("button", name="Next page").click()
        expect(page.get_by_text("Artists 13–17", exact=False)).to_be_visible()
        next_page = page.locator(".gallery-card").evaluate_all(
            "cards => cards.map(card => card.getAttribute('aria-label'))"
        )
        assert len(before_page) == 12 and len(next_page) == 5
        assert set(before_page).isdisjoint(next_page)
        assert [
            label.removeprefix("Open artwork by ").casefold() for label in before_page + next_page
        ] == legacy_order["foryou"]
        (target / f"ordered-{width}.json").write_text(
            json.dumps(before_page + next_page, indent=2), encoding="utf-8"
        )
        page.get_by_role("button", name="Previous page").click()
        expect(first).to_have_accessible_name("Open artwork by SingleHit")

        view.select_option("emerging")
        expect(page.locator(".gallery-card")).to_have_count(3)
        assert (
            page.locator(".gallery-card").evaluate_all(
                "cards => cards.map(card => card.getAttribute('aria-label').replace('Open artwork by ', '').toLowerCase())"
            )
            == legacy_order["emerging"]
        )
        expect(page.get_by_text("999 followers", exact=True)).to_be_visible()
        expect(page.locator(".gallery-card").nth(2)).to_have_accessible_name(
            "Open artwork by EveningCreator"
        )
        expect(
            page.locator(".gallery-card").nth(1).get_by_text("Familiar favorite")
        ).to_be_visible()
        expect(page.locator(".gallery-card").nth(2).get_by_text("Emerging match")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by NewestTie")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by DailyTotal")).to_have_count(0)
        expect(page.get_by_role("button", name="Open artwork by Former Spelling")).to_have_count(0)
        assert len(calls) == total_calls
        page.screenshot(path=target / f"emerging-{width}.png", full_page=True)

        page.get_by_label("Chicago time").select_option("evening")
        page.get_by_role("button", name="Show artists").click()
        prepare_evening = page.get_by_role("button", name="Prepare recommendations")
        expect(prepare_evening).to_be_disabled()
        expect(page.get_by_text("in about 15 seconds.", exact=False)).to_be_visible()
        preparation_clock[0] += 16
        page.clock.fast_forward(16_500)
        expect(prepare_evening).to_be_enabled()
        expect(page.locator(".gallery-card")).to_have_count(0)
        assert len(calls) == total_calls
        assert not errors
        browser.close()
