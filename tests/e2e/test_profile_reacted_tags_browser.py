import json
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from playwright.sync_api import Response, expect, sync_playwright
from social_fixture import OWNER, credentials, envelope, reacted_work


@pytest.mark.parametrize(
    ("width", "height", "theme", "during_update"),
    [(1440, 900, "dark", False), (768, 1024, "light", False), (768, 1024, "light", True)],
)
def test_profile_reacted_tags_walk_the_full_history_and_only_fetch_new_metadata(
    tmp_path: Path, width: int, height: int, theme: str, during_update: bool
) -> None:
    activity = ["initial"]
    history_calls: list[tuple[str | None, bool]] = []
    tag_batches: list[tuple[int, ...]] = []

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        action = request.url.path.rsplit("/", 1)[-1]
        if action == "user.getFollowingUsers":
            assert activity[0] == "import"
            return envelope([])
        if action == "tag.getVotableTags":
            batch = tuple(
                query["json"]["id"] for query in json.loads(request.url.params["input"]).values()
            )
            tag_batches.append(batch)
            assert len(batch) == 1
            tags: list[dict[str, object]] | None = (
                None if len(tag_batches) == 1 else [] if batch == (205,) else [{"name": "rare"}]
            )
            return httpx.Response(200, json=[{"result": {"data": {"json": tags}}}])
        assert action == "image.getInfinite"
        query = json.loads(request.url.params["input"])["json"]
        cursor = query.get("cursor")
        if "reactions" in query:
            include = "include" in query
            if activity[0] != "import":
                history_calls.append((cursor, include))
                if cursor == "middle" and history_calls.count(("middle", True)) == 1:
                    raise httpx.ReadTimeout(
                        "the fixture pauses before the rest of history", request=request
                    )
            if cursor is None:
                ids = range(1, 101)
                after = "middle"
            elif cursor == "middle":
                ids = range(100, 200)  # Provider overlap is not a second reaction.
                after = "tail"
            else:
                assert cursor == "tail"
                ids = range(200, 207 if activity[0] != "initial" else 206)
                after = None
            rows = []
            for ident in ids:
                row = reacted_work(ident)
                if include and ident != 205:
                    row["tags"] = (
                        [{"name": "common"}]
                        if ident <= 180
                        else [{"name": "rare"}]
                        if ident >= 200
                        else []
                    )
                rows.append(row)
            return envelope({"items": rows, "nextCursor": after})
        if "userId" in query:
            return envelope({"items": [], "nextCursor": None})
        ids = range(1, 51) if cursor is None else range(51, 101)
        return envelope(
            {
                "items": [
                    {
                        "id": ident,
                        "tags": [{"name": "rare"}] if ident == 1 else [{"name": "common"}],
                    }
                    for ident in ids
                ],
                "nextCursor": "comparison" if cursor is None else None,
            }
        )

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    snapshot = tmp_path / "social.json"
    snapshot.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="a" * 32,
            completed=int(time.time()),
            followed=frozenset(),
            reacted=frozenset({336}),
            names=frozenset({"legacy alias"}),
            works=205,
            reactions={"Heart": 205},
        ).model_dump_json(),
        encoding="utf-8",
    )
    snapshots = SocialSnapshots(snapshot, wire)
    corpus = tmp_path / "profile-uploads.sqlite"
    features = ProfileFeatures(wire, corpus)
    restarted = ProfileFeatures(wire, corpus)
    manifest = tmp_path / "modules" / "my-profile" / "app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/my-profile/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=snapshots,
            profile_features=features,
        )

    with (
        snapshots.running(),
        features.lifecycle(),
        restarted.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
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
        profile_responses: list[tuple[str, str, int]] = []

        def record(response: Response) -> None:
            if "/api/app-profile?" in response.url:
                method = response.request.method
                payload = response.request.post_data_json if method == "PUT" else None
                action = payload.get("action") if isinstance(payload, dict) else None
                profile_responses.append(
                    (method, action if isinstance(action, str) else "", response.status)
                )

        page.on("pageerror", lambda error: errors.append(error.message))
        page.on("response", record)
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        run = page.get_by_role("button", name="Analyze recent work and tags")
        run.click()
        expect(page.get_by_text("Reacted-work history is incomplete.", exact=False)).to_be_visible()
        expect(
            page.get_by_text("verified for 100 of 100 scanned works", exact=False)
        ).to_be_visible()
        assert history_calls == [(None, True), ("middle", True)] and tag_batches == []
        assert app.services.modules is not None
        app.services.modules.profile_features = restarted
        page.reload()
        expect(page.get_by_text("Reacted-work history is incomplete.", exact=False)).to_be_visible()
        run.click()
        expect(
            page.get_by_text("verified for 204 of 205 scanned works", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("rare · 5 works · 2.4% of scanned reacted works")).to_be_visible()
        expect(page.get_by_text("rare · 2.4× baseline · 5 works")).to_be_visible()
        expect(
            page.get_by_role("heading", name="Recent reactions · 150 sampled works")
        ).to_be_visible()
        assert history_calls == [(None, True), ("middle", True), ("middle", True), ("tail", True)]
        assert tag_batches == [(205,)]
        run.click()
        expect(
            page.get_by_text("verified for 205 of 205 scanned works", exact=False)
        ).to_be_visible()
        assert len(history_calls) == 4 and tag_batches == [(205,), (205,)]
        shots = Path("artifacts/foundation/profile-reacted-tags")
        shots.mkdir(parents=True, exist_ok=True)
        tags = page.get_by_role("heading", name="Reaction tags · 2 distinct").locator("..")
        tags.screenshot(path=shots / f"matched-{theme}-{width}.png")

        activity[0] = "import"
        profile_responses.clear()
        refresh = page.get_by_role("button", name="Refresh Civitai activity")
        if during_update:
            # Deliver a real concurrent preference change while the primary
            # control is pressed, just as a background projection can repaint.
            refresh.scroll_into_view_if_needed()
            box = refresh.bounding_box()
            assert box is not None
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            assert page.evaluate(
                """async () => {
                  const response = await fetch("/api/app-profile?app_id=my-profile", {
                    method: "PUT",
                    headers: {"Content-Type": "application/json"},
                    body: JSON.stringify({action: "schedule", desired: true}),
                  });
                  if (!response.ok) return false;
                  window.dispatchEvent(new Event("discovery-content-change"));
                  return true;
                }"""
            )
            expect(page.get_by_label("Automatically refresh Civitai activity")).to_be_checked()
            page.mouse.up()
        else:
            refresh.click()
        try:
            expect(page.locator(".profile-metrics dd").first).to_have_text("206")
        except AssertionError as error:
            saved, state = snapshots.read(OWNER)
            raise AssertionError(
                f"{error}\nProfile responses: {profile_responses[-12:]}. "
                f"Saved works: {saved.works if saved else None}; import state: {state}."
            ) from error
        assert [status for _, action, status in profile_responses if action == "import"] == [200]
        activity[0] = "incremental"
        run.click()
        expect(
            page.get_by_text("verified for 206 of 206 scanned works", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("rare · 6 works · 2.9% of scanned reacted works")).to_be_visible()
        assert history_calls[-3:] == [(None, False), ("middle", False), ("tail", False)]
        assert tag_batches == [(205,), (205,), (206,)]
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        page.evaluate("scrollTo(0, 0)")
        page.wait_for_function("scrollY === 0")
        page.screenshot(path=shots / f"complete-{theme}-{width}.png", full_page=True)
        browser.close()
