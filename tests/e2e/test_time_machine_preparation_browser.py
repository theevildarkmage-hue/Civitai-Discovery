import hashlib
import io
import json
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import serve
from discovery_core.app_packages import PackageManager
from discovery_core.civitai_gateway import ENDPOINT, ListingGateway
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshots
from discovery_core.time_machine import TimeMachine
from discovery_core.time_machine_jobs import TimeMachineJobs
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope

MODULE = "time-machine"
CREATORS = {451: "Cedar", 452: "Fir", 453: "Elm"}


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_time_machine_stops_and_resumes_without_losing_a_committed_creator(
    tmp_path: Path, width: int, height: int
) -> None:
    entered, release = threading.Event(), threading.Event()
    reads: list[int] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope(list(CREATORS))
        if request.url.path.endswith("image.getInfinite"):
            return envelope({"items": [], "nextCursor": None})
        if "user.getCreator" in request.url.path:
            batch = json.loads(request.url.params["input"])
            return httpx.Response(
                200,
                json=[
                    envelope({"id": ident, "username": CREATORS[ident]}).json()
                    for row in batch.values()
                    if (ident := row["json"]["id"])
                ],
            )
        assert str(request.url).startswith(ENDPOINT + "?")
        assert request.url.params["sort"] == "Oldest"
        assert request.url.params.get("cursor") is None
        creator = int(request.url.params["userId"])
        reads.append(creator)
        if creator == 452 and not entered.is_set():
            entered.set()
            assert release.wait(12), "The owned fixture did not release the held request."
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": creator + 100,
                        "userId": creator,
                        "username": CREATORS[creator],
                        "createdAt": "2025-09-16T06:50:00Z",
                        "browsingLevel": 1,
                        "type": "image",
                        "url": "https://image.civitai.com/fixture/preparation.png",
                    }
                ],
                "metadata": {},
            },
        )

    transport = httpx.MockTransport(upstream)

    def cover(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/fixture/preparation.png"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    wire = SocialGateway(credentials, transport)
    signals = SocialSnapshots(tmp_path / "signals.json", wire)
    store = TimeMachine(tmp_path / "history.sqlite")
    jobs = TimeMachineJobs(store, wire, ListingGateway(credentials, engine=transport))
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("app.json", Path("modules/time-machine/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=signals,
            time_machine=jobs,
        )

    captures = Path("artifacts/foundation/time-machine-preparation")
    captures.mkdir(parents=True, exist_ok=True)
    with (
        signals.running(),
        jobs.lifecycle(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            fixture_social=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(cover)),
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
        page.on(
            "response",
            lambda response: (
                errors.append(f"HTTP {response.status}") if response.status >= 400 else None
            ),
        )
        try:
            page.goto(app.url)
            page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
            page.get_by_text("Manage packages and reviewed releases").click()
            page.get_by_label("Or choose a .cadapp file").set_input_files(
                {
                    "name": "time-machine.cadapp",
                    "mimeType": "application/zip",
                    "buffer": package.getvalue(),
                }
            )
            page.get_by_label("Package SHA-256").fill(
                hashlib.sha256(package.getvalue()).hexdigest()
            )
            page.get_by_role("button", name="Install or update package").click()
            page.get_by_role("button", name="Enable Time Machine").click()
            page.get_by_role("button", name="Open Time Machine").click()
            page.get_by_role("button", name="Import Civitai activity").click()
            prepare = page.get_by_role("button", name="Prepare history")
            prepare.click()
            expect(page.get_by_text("1 of 3 creators prepared.", exact=False)).to_be_visible()
            assert entered.wait(3)
            cedar = page.get_by_role("button", name="Open oldest unseen work by Cedar")
            expect(cedar).to_be_visible()
            cedar.locator(".artist-preview img").evaluate("(img) => img.decode()")
            cedar.evaluate("card => card.setAttribute('data-same-card', 'yes')")
            progress = page.get_by_role("progressbar", name="Followed creators prepared")
            expect(progress).to_have_attribute("value", "1")
            expect(cedar.get_by_text("0 of 1 seen", exact=True)).to_be_visible()
            checkpoint = store.checkpoint(OWNER, 451)
            assert checkpoint is not None and checkpoint.finished
            jobs.stop(OWNER + 1, MODULE)
            jobs.stop(OWNER, "another-module")
            assert not jobs.status(OWNER, MODULE)["stopping"]
            page.screenshot(path=captures / f"preparing-{width}.png")

            page.get_by_role("button", name="Stop history preparation").click()
            expect(page.get_by_text("Stopping history preparation.", exact=False)).to_be_visible()
            expect(cedar).to_be_visible()
            expect(cedar).to_have_attribute("data-same-card", "yes")
            assert reads == [451, 452]
            assert store.checkpoint(OWNER, 452) is None
            cedar.click()
            detail = page.get_by_role("dialog")
            expect(detail.get_by_text("Collection record 551", exact=False)).to_be_visible()
            detail.locator("img").evaluate("(img) => img.decode()")
            page.screenshot(path=captures / f"detail-during-stop-{width}.png")
            detail.get_by_role("button", name="Close detail", exact=True).click()
            expect(cedar).to_be_focused()
            release.set()
            expect(page.get_by_text("History preparation stopped.", exact=False)).to_be_visible()
            assert reads == [451, 452] and store.checkpoint(OWNER, 451) == checkpoint
            assert store.checkpoint(OWNER, 452) is None
            assert store.checkpoint(OWNER, 453) is None
            page.screenshot(path=captures / f"stopped-{width}.png")

            prepare.click()
            expect(page.get_by_text("3 of 3 creators prepared.", exact=False)).to_be_visible()
            expect(
                page.get_by_role("button", name="Open oldest unseen work by Fir")
            ).to_be_visible()
            expect(
                page.get_by_role("button", name="Open oldest unseen work by Elm")
            ).to_be_visible()
            expect(progress).to_have_attribute("value", "3")
            expect(cedar).to_have_attribute("data-same-card", "yes")
            assert reads == [451, 452, 452, 453] and store.checkpoint(OWNER, 451) == checkpoint
            page.screenshot(path=captures / f"resumed-{width}.png")
            assert not errors
        finally:
            release.set()
            browser.close()
