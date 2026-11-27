import base64
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import Literal

import httpx
import pytest
from community_notice_fixture import Feed, Metadata, row
from conftest import serve
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, CommunityArtwork
from discovery_core.main import LocalServices
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from gallery_fixture import sample_image
from playwright.sync_api import expect, sync_playwright
from social_fixture import envelope


class ModelMetadata(Metadata):
    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        selected = super().lookup(artwork, owner, allowed, deadline, tags=tags)
        if selected is None:
            return None
        labels = {
            1: "Flux.1 D | SDXL 1.0",
            2: "Flux.1 D",
            5: "SDXL 1.0",
            6: "Flux.1 D",
            7: "Pony",
            10: "Private label",
            11: "Veo 3",
        }
        if artwork in (2, 5):
            selected = replace(selected, creator=101, username="Creator 1")
        if artwork == 11:
            selected = replace(selected, source="https://image.civitai.com/fixture/a.webm")
        return replace(selected, base_model=labels.get(artwork))


def test_community_model_observations_come_only_from_verified_public_records() -> None:
    fields: dict[str, object] = {"baseModel": "Flux.1 D | SDXL 1.0"}
    listing: dict[str, object] = {
        "id": 1,
        "type": "image",
        "browsingLevel": 1,
        "url": "https://image.civitai.com/fixture/a.png",
        "username": "FixtureCreator",
        "baseModel": "Pony",
    }

    def transport(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer fixture-model-observation"
        assert request.url.host == "civitai.red" and "cookie" not in request.headers
        if request.url.path == "/api/v1/images":
            return httpx.Response(200, json={"items": [listing]})
        assert request.url.path.endswith("image.get")
        return envelope(
            {
                "id": 1,
                "type": "image",
                "nsfwLevel": 1,
                "availability": "Public",
                "ingestion": "Scanned",
                "user": {"id": 101, "username": "FixtureCreator"},
                "publishedAt": "2024-10-01T00:00:00Z",
                **fields,
            }
        )

    service = CommunityArtwork(
        lambda: (7, "fixture-model-observation"),
        httpx.MockTransport(transport),
    )

    def inspect() -> CommunityArt | None:
        return service.lookup(1, 7, lambda: True, monotonic() + 8, tags=False)

    current = inspect()
    assert current and current.base_model == "Flux.1 D | SDXL 1.0"
    fields["baseModel"] = ["Unknown", "\u0000invalid"]
    fallback = inspect()
    assert fallback and fallback.base_model == "Pony"
    listing.pop("baseModel")
    unknown = inspect()
    assert unknown and unknown.base_model is None
    listing["browsingLevel"] = 0
    assert inspect() is None


@pytest.mark.parametrize(
    ("width", "height", "theme"),
    [(1440, 900, "dark"), (768, 1024, "light")],
)
def test_community_model_filters_match_notice_counts_and_carousel_results(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    manifest = tmp_path / "modules/community/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/community/app.json").read_bytes())
    feed = Feed()
    feed.rows[None] = (
        [
            row(1),
            {**row(2), "creatorId": 101},
            row(4),
            {**row(5), "creatorId": 101},
            row(10),
            row(11),
        ],
        None,
    )
    broker = Community(feed, ModelMetadata())
    clip = base64.b64decode(Path("tests/fixtures/solid-color-video.b64").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(
            tmp_path, services.settings, services.recovery, lambda _: [], community=broker
        )

    def media(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "image.civitai.com" and "authorization" not in request.headers
        video = request.url.path.endswith(".webm")
        return httpx.Response(
            200,
            content=clip if video else sample_image(),
            headers={"Content-Type": "video/webm" if video else "image/png"},
        )

    captures = Path("artifacts/foundation/community-models/captures")
    captures.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            fixture_owner=7,
            module_factory=registry,
            media=MediaRelay(httpx.MockTransport(media)),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            reduced_motion="reduce",
            service_workers="block",
        )
        failures: list[str] = []
        page.on("pageerror", lambda failure: failures.append(failure.message))
        page.clock.install()
        page.goto(app.url)
        manager = page.get_by_role("navigation").get_by_role("button", name="App Manager")
        manager.click()
        page.get_by_role("button", name="Enable Community").click()
        page.get_by_role("button", name="Open Community").click()
        gallery = page.locator(".community-cards .artist-card")
        expect(gallery).to_have_count(3)
        control = page.get_by_text("Generation filters", exact=True)
        control.click()
        picker = page.get_by_label("Generation model", exact=True)
        assert picker.locator("option").all_text_contents() == [
            "All models",
            "Flux.1 D · 2",
            "SDXL 1.0 · 2",
            "Unknown · 1",
            "Veo 3 · 1",
        ]
        find = page.get_by_label("Find a model")
        find.fill("sdxl")
        assert picker.locator("option:not([hidden])").all_text_contents() == [
            "All models",
            "SDXL 1.0 · 2",
        ]
        find.fill("No matching model")
        expect(page.get_by_text("No model labels match this search.")).to_be_visible()
        find.fill("")
        picker.select_option("Flux.1 D")
        expect(gallery).to_have_count(1)
        expect(gallery.get_by_text("1 of 2 · image")).to_be_visible()
        link = gallery.get_by_role("link", name="Open on Civitai", exact=False)
        expect(link).to_have_attribute("href", "https://civitai.com/images/1")
        older = gallery.get_by_role("button", name="Browse older artwork")
        with page.expect_request(
            lambda request: "/api/app-community-artwork?" in request.url
        ) as move:
            older.click()
        assert "model=Flux.1+D" in move.value.url
        expect(link).to_have_attribute("href", "https://civitai.com/images/2")
        older.click()
        expect(link).to_have_attribute("href", "https://civitai.com/images/1")
        assert feed.calls == [None]
        page.screenshot(path=captures / f"model-picker-{width}.png")
        page.get_by_role("button", name="Open content settings").click()
        expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
        page.get_by_role("navigation").get_by_role("button", name="Community", exact=True).click()
        expect(gallery).to_have_count(1)
        expect(link).to_have_attribute("href", "https://civitai.com/images/1")
        page.get_by_text("Generation filters · 1", exact=True).click()
        assert picker.evaluate(
            "select => Array.from(select.selectedOptions, option => option.value)"
        ) == [
            "Flux.1 D",
        ]
        assert feed.calls == [None]
        direct = app.url + "/api/app-community-artwork?app_id=community&artwork=1&step=older"
        assert page.request.get(direct + "&model=Veo+3").status == 404

        feed.rows[None] = ([row(7, 26), row(10, 26), row(1)], None)
        with page.expect_response(
            lambda response: "&notice=all&model=Flux.1+D" in response.url
        ) as mismatched:
            page.clock.fast_forward(60_500)
        assert mismatched.value.json()["count"] == 0
        feed.rows[None] = ([row(6, 26), row(7, 26), row(10, 26), row(1)], None)
        with page.expect_response(
            lambda response: "&notice=all&model=Flux.1+D" in response.url
        ) as matched:
            page.clock.fast_forward(60_500)
        assert matched.value.json()["count"] == 1
        expect(page.get_by_text("1 new recommendation", exact=True)).to_be_visible()
        page.get_by_label("Media on this page").select_option("video")
        expect(picker.locator("option")).to_have_text(["All models", "Veo 3 · 1"])
        expect(page.get_by_role("button", name="Open artwork by Creator 11")).to_be_visible()
        page.get_by_role("button", name="Clear Community filters").click()
        expect(gallery).to_have_count(3)
        expect(page.get_by_label("Media on this page")).to_have_value("all")
        picker.select_option("SDXL 1.0")
        feed.rows[None] = ([row(7), row(10)], None)
        page.get_by_role("button", name="Refresh recommendations").click()
        expect(
            page.get_by_text("No recommendations match your current filters", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("Community is temporarily unavailable.")).to_have_count(0)
        expect(gallery).to_have_count(0)
        page.get_by_text("Generation filters · 1", exact=True).click()
        page.get_by_role("button", name="Clear Community filters").click()
        expect(page.get_by_role("button", name="Open artwork by Creator 7")).to_be_visible()
        expect(page.get_by_role("button", name="Open artwork by Creator 10")).to_have_count(0)
        assert (
            page.request.get(
                app.url + "/api/app-media?app_id=community&community=true&artwork=10"
            ).status
            == 404
        )
        assert not failures
        browser.close()
