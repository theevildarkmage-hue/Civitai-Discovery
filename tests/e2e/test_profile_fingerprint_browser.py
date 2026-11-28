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
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope, reacted_work


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_profile_fingerprint_resumes_historical_sample_and_only_refreshes_new_pages(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    history_cursors: list[str | None] = []
    labels: list[int] = []
    new_uploads: list[int] = []

    # Match the pinned v3 recent_work_fingerprint case: 15 posts, 90/100
    # generic and 5/100 distinctive baseline tags, two model versions.
    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "civitai.red"
        if request.url.path.startswith("/api/v1/model-versions/"):
            assert "authorization" not in request.headers and "cookie" not in request.headers
            version = int(request.url.path.rsplit("/", 1)[-1])
            assert version in {99, 100}
            labels.append(version)
            if version == 100 and labels.count(100) == 1:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={
                    "id": version,
                    "name": f"Version {version}",
                    "modelId": version + 1000,
                    "model": {"name": f"Model {version}"},
                },
            )
        assert request.url.path == "/api/trpc/image.getInfinite"
        assert request.headers["authorization"] == "Bearer " + credentials()[1]
        query = json.loads(request.url.params["input"])["json"]
        assert query["browsingLevel"] == 3
        if "reactions" in query:
            return envelope(
                {
                    "items": [{**reacted_work(200), "tags": [{"name": "distinctive"}]}],
                    "nextCursor": None,
                }
            )
        cursor = query.get("cursor")
        if "userId" in query:
            assert query["userId"] == OWNER and query["publishedOnly"]
            history_cursors.append(cursor)
            if cursor == "older" and history_cursors.count("older") == 1:
                raise httpx.ReadTimeout("first historical request interrupted", request=request)
            ids = [*new_uploads, *range(1, 11)] if cursor is None else list(range(11, 16))
            rows = [
                {
                    "id": ident,
                    "user": {"id": OWNER},
                    "browsingLevel": 1,
                    "createdAt": f"2026-08-{ident:02d}T00:00:00Z"
                    if ident <= 15
                    else f"2026-09-{ident - 100:02d}T00:00:00Z",
                    "tags": [{"name": "generic"}]
                    + ([{"name": "distinctive"}] if ident <= 5 else []),
                    "modelVersionIds": [99 if ident <= 8 else 100],
                    "caption": "omitted-private-provider-field",
                }
                for ident in ids
            ]
            return envelope({"items": rows, "nextCursor": "older" if cursor is None else None})
        baseline_ids = range(1, 51) if cursor is None else range(51, 101)
        return envelope(
            {
                "items": [
                    {
                        "id": ident,
                        "tags": ([{"name": "generic"}] if ident <= 90 else [])
                        + ([{"name": "distinctive"}] if ident <= 5 else []),
                    }
                    for ident in baseline_ids
                ],
                "nextCursor": "baseline" if cursor is None else None,
            }
        )

    wire = SocialGateway(credentials, httpx.MockTransport(provider))
    snapshot_path = tmp_path / "social.json"
    snapshot_path.write_text(
        SocialSnapshot(
            owner=OWNER,
            generation="a" * 32,
            completed=int(time.time()),
            followed=frozenset(),
            reacted=frozenset({336}),
            names=frozenset({"legacy alias"}),
            works=1,
            reactions={"Heart": 1},
        ).model_dump_json(),
        encoding="utf-8",
    )
    snapshots = SocialSnapshots(snapshot_path, wire)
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
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Enable My Profile").click()
        page.get_by_role("button", name="Open My Profile").click()
        run = page.get_by_role("button", name="Analyze recent work and tags")
        profile_url = f"{app.url}/api/app-profile?app_id=my-profile"
        page.clock.install()
        with page.expect_response(
            lambda response: response.url == profile_url and response.request.method == "PUT"
        ) as analysis:
            run.click()
        assert analysis.value.ok
        worker = features.worker
        assert worker is not None
        worker.join(10)
        assert not worker.is_alive(), "The profile analysis worker did not finish"
        page.clock.fast_forward(1_101)
        expect(
            page.get_by_text("Based on 10 public uploads saved so far.", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("Some signals could not be matched.", exact=False)).to_be_visible()
        assert history_cursors == [None, "older"]
        assert labels == [99, 100]
        expect(page.get_by_text("Version 100", exact=True)).to_be_visible()
        shots = Path("artifacts/foundation/profile-fingerprint")
        shots.mkdir(parents=True, exist_ok=True)

        def capture(label: str) -> None:
            page.evaluate("scrollTo(0, 0)")
            page.wait_for_function("() => scrollY === 0")
            page.screenshot(path=shots / f"{label}-{theme}-{width}.png", full_page=True)

        capture("partial")
        assert app.services.modules is not None
        assert restarted.current is None
        app.services.modules.profile_features = restarted
        page.reload()
        expect(
            page.get_by_text("Based on 10 public uploads saved so far.", exact=False)
        ).to_be_visible()
        assert history_cursors == [None, "older"] and labels == [99, 100]
        run.click()
        expect(page.get_by_text("Based on 15 public uploads", exact=False)).to_be_visible()
        expect(page.get_by_text("distinctive · 5 of 15 · 33.3% · 6.7× baseline")).to_be_visible()
        expect(page.get_by_text("generic · 15 of 15", exact=False)).to_have_count(0)
        first = page.get_by_role("link", name="Model 99 · Version 99")
        expect(first).to_have_attribute("href", "https://civitai.red/models/1099?modelVersionId=99")
        expect(page.get_by_role("link", name="Model 100 · Version 100")).to_be_visible()
        expect(page.get_by_text("8 works · 53.3%")).to_be_visible()
        assert history_cursors == [None, "older", "older"] and labels == [99, 100, 100]
        capture("legacy-corpus")
        fingerprint = page.get_by_role("heading", name="Your creative fingerprint").locator("..")
        fingerprint.screenshot(path=shots / f"focused-{theme}-{width}.png")
        new_uploads.extend([101, 102])
        run.click()
        expect(page.get_by_text("Based on 17 public uploads", exact=False)).to_be_visible()
        expect(page.get_by_text("9 works · 52.9%")).to_be_visible()
        assert history_cursors == [None, "older", "older", None] and labels == [99, 100, 100]
        raw = corpus.read_bytes()
        assert b"omitted-private-provider-field" not in raw and credentials()[1].encode() not in raw
        assert not errors
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        capture("incremental")
        browser.close()
