import json
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.archive import Artwork
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.civitai_gateway import ListingGateway
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_seen import SeenStore
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.recommendations import Recommendations
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from discovery_core.time_machine import HistoryCursor, TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import DAY, gallery_fixture
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_my_profile_deletes_only_its_owned_discovery_data(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    started, release = Event(), Event()
    clock = [time.time()]
    provider_calls: list[str] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        action = request.url.path.rsplit("/", 1)[-1]
        provider_calls.append(action)
        assert request.method == "GET" and request.url.host == "civitai.red"
        if action == "user.getFollowingUsers":
            return envelope([452])
        assert action == "image.getInfinite"
        query = json.loads(request.url.params["input"])["json"]
        assert "reactions" in query
        if not started.is_set():
            started.set()
            assert release.wait(12)
        return envelope(
            {
                "items": [
                    {
                        "id": 42,
                        "user": {"id": 451, "username": "Aster"},
                        "reactions": [{"reaction": "Like", "userId": OWNER}],
                    }
                ],
                "nextCursor": None,
            }
        )

    archive = gallery_fixture(tmp_path)
    saved_archive = archive.overview()
    seen = SeenStore(tmp_path / "seen.sqlite")
    seen.record(OWNER, [(1, "DailyTotal")], DAY)
    counts = FollowerCounts(tmp_path / "followers.sqlite", lambda: clock[0])
    counts.record(OWNER, [(451, "Aster", 17)], clock[0] - 1)
    counts.record(OWNER + 1, [(451, "Aster", 23)], clock[0] - 1)
    source = tmp_path / "social.json"
    source.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="a" * 32,
            completed=int(clock[0]),
            followed=frozenset({452}),
            reacted=frozenset({451}),
            names=frozenset({"aster"}),
            works=3,
            creator_names={451: "Aster"},
            reactions={"Heart": 3},
            reaction_counts={451: 3},
        ).model_dump_json(),
        encoding="utf-8",
    )
    wire = SocialGateway(credentials, httpx.MockTransport(upstream))
    snapshots = SocialSnapshots(source, wire, lambda: clock[0])
    features = ProfileFeatures(wire)
    gallery = ArchiveGallery(archive)
    recommendations = Recommendations(gallery, wire, counts)
    history = TimeMachine(tmp_path / "history.sqlite")
    history.put(
        HistoryCursor(OWNER, 452, "Birch", None, False, 0),
        (
            Artwork(
                41,
                1_750_000_000_000,
                "Birch",
                creator_id=452,
                media_type="image",
                rating=1,
                availability="available",
            ),
        ),
        None,
    )
    checkpoint = history.checkpoint(OWNER, 452)
    history_jobs = TimeMachineJobs(
        history, wire, ListingGateway(credentials, engine=httpx.MockTransport(upstream))
    )
    for module in ("my-profile", "daily-gallery", "time-machine"):
        manifest = tmp_path / "modules" / module / "app.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(Path(f"modules/{module}/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda limit: archive.previews(("PG", "PG-13"), limit=limit),
            gallery=gallery,
            social=snapshots,
            recommendations=recommendations,
            time_machine=history_jobs,
            profile_features=features,
            seen=seen,
        )

    with (
        snapshots.running(),
        features.lifecycle(),
        history_jobs.lifecycle(),
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="dark" if theme == "dark" else "light",
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        posted: list[str] = []
        endpoint = f"{app.url}/api/local-discovery-reset"
        page.on("pageerror", lambda error: errors.append(error.message))
        page.on(
            "request",
            lambda request: posted.append(request.method) if request.url == endpoint else None,
        )
        confirmation = {"confirmation": "delete-local-discovery"}
        assert page.request.put(endpoint, data=confirmation).status == 403
        assert (
            page.request.put(
                endpoint, headers={"Origin": app.url}, data={**confirmation, "owner": OWNER + 1}
            ).status
            == 422
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        for name in ("My Profile", "Daily Gallery", "Time Machine"):
            page.get_by_role("button", name=f"Enable {name}").click()
        page.get_by_role("button", name="Open Time Machine").click()
        expect(
            page.get_by_role("button", name="Open oldest unseen work by Birch", exact=True)
        ).to_be_visible()
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Open My Profile").click()
        expect(page.get_by_text("Heart · 3 · 100%", exact=False)).to_be_visible()
        page.get_by_role("button", name="Analyze recent work and tags").click()
        assert started.wait(5)
        try:
            reset = page.get_by_role("button", name="Delete local discovery data")
            reset.click()
            dialog = page.get_by_role("dialog", name="Delete local discovery data?")
            expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
            expect(dialog.get_by_text("Your archived galleries", exact=False)).to_be_visible()
            shots = Path("artifacts/foundation/profile-reset")
            shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=shots / f"confirm-{theme}-{width}.png")
            page.keyboard.press("Escape")
            expect(dialog).not_to_be_visible()
            expect(reset).to_be_focused()
            assert posted == [] and source.is_file()
            assert counts.lookup(OWNER, [451])[451].count == 17

            reset.click()
            with page.expect_response(endpoint) as deletion:
                dialog.get_by_role("button", name="Delete local discovery data").click()
            assert deletion.value.ok and deletion.value.json() == {"deleted": True}
            expect(page.get_by_text("Local discovery data deleted.", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Import Civitai activity")).to_be_visible()
            expect(page.get_by_role("heading", name="Reaction mix")).to_have_count(0)
            assert posted == ["PUT"] and provider_calls == ["image.getInfinite"]
            assert not source.exists() and not counts.lookup(OWNER, [451])
            assert counts.lookup(OWNER + 1, [451])[451].count == 23
            assert seen.artwork(OWNER, [1]) == frozenset({1})
            assert archive.overview() == saved_archive
            page.screenshot(path=shots / f"cleared-{theme}-{width}.png")
        finally:
            release.set()
        assert features.worker is not None
        features.worker.join(4)
        assert not features.worker.is_alive() and features.current is None
        page.reload()
        expect(page.get_by_role("button", name="Import Civitai activity")).to_be_visible()
        expect(page.get_by_role("heading", name="Reaction mix")).to_have_count(0)
        navigation = page.get_by_role("navigation")
        navigation.get_by_role("button", name="Daily Gallery", exact=True).click()
        old_creator = page.get_by_role(
            "button", name="Open artwork by DailyTotal, seen", exact=True
        )
        more = page.get_by_role("button", name="Load more artists", exact=True)
        expect(more).to_be_visible()
        expect(old_creator).to_have_count(0)
        more.click()
        expect(old_creator).to_be_visible()
        navigation.get_by_role("button", name="Time Machine", exact=True).click()
        expect(
            page.get_by_text("Import your Civitai activity to find creators you follow.")
        ).to_be_visible()
        expect(
            page.get_by_role("button", name="Open oldest unseen work by Birch", exact=True)
        ).to_have_count(0)
        assert history.checkpoint(OWNER, 452) == checkpoint
        navigation.get_by_role("button", name="My Profile", exact=True).click()
        profile_url = f"{app.url}/api/app-profile?app_id=my-profile"
        page.clock.install()
        with page.expect_response(
            lambda response: response.url == profile_url and response.request.method == "PUT"
        ) as started_import:
            page.get_by_role("button", name="Import Civitai activity").click()
        assert started_import.value.ok and started_import.value.json()["personal"]["refreshing"]
        expect(
            page.get_by_text("Importing your follows and reactions from Civitai.")
        ).to_be_visible()
        imported = snapshots.worker
        assert imported is not None
        imported.join(5)
        assert not imported.is_alive(), "The explicit import worker did not finish"
        # Advance the regular UI poll without issuing a replacement request.
        page.clock.fast_forward(1_101)
        expect(page.get_by_text("Like · 1 · 100%", exact=False)).to_be_visible()
        assert not source.exists() and posted == ["PUT"] and not errors
        reopened = SocialSnapshots(source, wire, lambda: clock[0])
        activity, status = reopened.read(OWNER)
        assert activity is not None and status["state"] == "ready"
        assert activity.works == 1 and activity.reactions == {"Like": 1}
        assert activity.followed == frozenset({452}) and activity.creator_reactions(451) == 1
        assert reopened.read(OWNER + 1)[0] is None
        assert Counter(provider_calls) == {"image.getInfinite": 2, "user.getFollowingUsers": 1}
        browser.close()
