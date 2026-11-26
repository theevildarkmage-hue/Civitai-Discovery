import base64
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

VIDEO_URL = "https://image.civitai.com/fixture/oldest.webm"
IMAGE_URL = "https://image.civitai.com/fixture/oldest.png"


def work(ident: int, actor: int, name: str, rating: int = 1) -> dict[str, object]:
    return {
        "id": ident,
        "userId": actor,
        "username": name,
        "browsingLevel": rating,
        "type": "video" if ident == 2 else "image",
        "createdAt": f"2025-01-{ident:02}T00:00:00Z",
        "url": VIDEO_URL if ident == 2 else IMAGE_URL,
        "stats": {},
    }


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_time_machine_primes_independently_and_reloads_progress(
    tmp_path: Path,
    width: int,
    height: int,
) -> None:
    hits: list[tuple[int, str | None]] = []
    video = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def upstream(request: httpx.Request) -> httpx.Response:
        action = request.url.path
        if action.endswith("user.getFollowingUsers"):
            return envelope([451, 452])
        if action.endswith("image.getInfinite"):
            return envelope({"items": [], "nextCursor": None})
        if "user.getCreator" in action:
            params = json.loads(request.url.params["input"])
            by_id = {451: "Aster", 452: "Birch"}
            return httpx.Response(
                200,
                json=[
                    {"result": {"data": {"json": {"id": actor, "username": by_id[actor]}}}}
                    for item in params.values()
                    if (actor := item["json"]["id"])
                ],
            )
        assert str(request.url).startswith(ENDPOINT + "?") and request.method == "GET"
        assert request.url.params["sort"] == "Oldest"
        ident = int(request.url.params["userId"])
        cursor = request.url.params.get("cursor")
        hits.append((ident, cursor))
        if ident == 452:
            return httpx.Response(200, json={"items": [work(6, 452, "Birch")], "metadata": {}})
        if cursor:
            return httpx.Response(200, json={"items": [work(4, 451, "Aster")], "metadata": {}})
        return httpx.Response(
            200,
            json={
                "items": [work(1, 451, "Aster"), work(2, 451, "Aster"), work(3, 451, "Aster", 16)],
                "metadata": {"nextCursor": "advance"},
            },
        )

    def media(request: httpx.Request) -> httpx.Response:
        if str(request.url) == VIDEO_URL:
            return httpx.Response(200, content=video, headers={"Content-Type": "video/webm"})
        assert str(request.url) == IMAGE_URL
        return httpx.Response(200, content=sample_image(), headers={"Content-Type": "image/png"})

    relay = httpx.MockTransport(upstream)
    wire = SocialGateway(credentials, relay)
    personal = SocialSnapshots(tmp_path / "signals.json", wire)
    history = TimeMachineJobs(
        TimeMachine(tmp_path / "history.sqlite"),
        wire,
        ListingGateway(credentials, engine=relay),
    )
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr("app.json", Path("modules/time-machine/app.json").read_bytes())
    prebuilt = payload.getvalue()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            social=personal,
            time_machine=history,
        )

    with (
        history.lifecycle(),
        personal.running(),
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=OWNER,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
            media=MediaRelay(httpx.MockTransport(media)),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "time-machine.cadapp", "mimeType": "application/zip", "buffer": prebuilt}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(prebuilt).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        page.get_by_role("button", name="Enable Time Machine").click()
        page.get_by_role("button", name="Open Time Machine").click()
        page.get_by_role("button", name="Import Civitai activity").click()
        expect(page.get_by_text("0 of 2 creators prepared.", exact=False)).to_be_visible()
        assert not hits
        page.get_by_role("button", name="Prepare history").click()
        expect(page.get_by_text("2 of 2 creators prepared.", exact=False)).to_be_visible()
        assert hits == [(451, None), (452, None)]
        aster = page.get_by_role("button", name="Open oldest unseen work by Aster")
        birch = page.get_by_role("button", name="Open oldest unseen work by Birch")
        expect(aster).to_be_visible()
        expect(birch).to_be_visible()
        target = Path("artifacts/p7/time-machine")
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=target / f"walk-{width}.png", full_page=True)
        aster.click()
        modal = page.get_by_role("dialog")
        expect(modal.get_by_text("Collection record 1", exact=False)).to_be_visible()
        modal.get_by_role("button", name="Mark as seen").click()
        expect(modal).not_to_be_visible()
        aster.click()
        expect(modal.get_by_text("Collection record 2", exact=False)).to_be_visible()
        player = modal.locator("video")
        player.evaluate("(video) => video.play()")
        page.wait_for_function("document.querySelector('#app-detail-media video')?.currentTime > 0")
        page.screenshot(path=target / f"video-{width}.png")
        page.keyboard.press("Escape")
        page.reload()
        expect(
            page.get_by_role("navigation").get_by_role("button", name="Time Machine", exact=True)
        ).to_have_attribute("aria-current", "page")
        aster.click()
        expect(modal.get_by_text("Collection record 2", exact=False)).to_be_visible()
        assert hits == [(451, None), (452, None)]
        page.keyboard.press("Escape")
        find = page.get_by_label("Find a followed creator")
        find.fill("ast")
        page.get_by_role("button", name="Open history for Aster").click()
        expect(page.get_by_text("1 of 2 known works seen.", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork 2 by Aster")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork 3 by Aster")).to_have_count(0)
        assert hits == [(451, None), (452, None)]
        page.get_by_role("button", name="Load more creator work").click()
        expect(page.get_by_role("button", name="Open artwork 4 by Aster")).to_be_visible()
        assert hits == [(451, None), (452, None), (451, "advance")]
        page.screenshot(path=target / f"creator-{width}.png", full_page=True)
        page.get_by_role("button", name="Back to the Time Machine walk").click()
        expect(aster).to_be_visible()
        assert page.locator("body").evaluate("(el) => el.scrollWidth <= innerWidth + 1")
        browser.close()
