import json
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.modules import ModuleRegistry
from discovery_core.profile_features import ProfileFeatures
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import PublishedSocial, SocialSnapshots
from playwright.sync_api import expect, sync_playwright
from social_fixture import OWNER, credentials, envelope


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_profile_restarts_at_cursor_50000_and_publishes_the_complete_mix(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    now = [1_800_000_000]
    cursors: list[int] = []
    manifest = tmp_path / "modules/my-profile/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/my-profile/app.json").read_bytes())
    shots = Path("artifacts/foundation/large-profile-scan")
    shots.mkdir(parents=True, exist_ok=True)

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.method == "GET"
        assert request.headers["authorization"] == "Bearer " + credentials()[1]
        if request.url.path.endswith("/user.getFollowingUsers"):
            return envelope([601])
        assert request.url.path.endswith("/image.getInfinite")
        fields = json.loads(request.url.params["input"])["json"]
        assert fields["cursor"] == 50_000 and fields["limit"] == 100 and "include" not in fields
        cursors.append(fields["cursor"])
        if len(cursors) == 1:
            return httpx.Response(503)
        return envelope(
            {
                "items": [
                    {
                        "id": artwork,
                        "user": {"id": creator, "username": "Fixture Artist"},
                        "reactions": [{"userId": OWNER, "reaction": reaction}],
                    }
                    for artwork, creator, reaction in [(1, 601, "Dislike"), (50_001, 602, "Laugh")]
                ],
                "nextCursor": None,
            }
        )

    gateway = SocialGateway(credentials, httpx.MockTransport(upstream))
    errors: list[str] = []
    with sync_playwright() as play:
        browser = play.chromium.launch()
        for phase in ("outage", "restart"):
            social = SocialSnapshots(tmp_path / "social.json", gateway, lambda: now[0])
            features = ProfileFeatures(gateway)

            def registry(
                services: LocalServices,
                social: SocialSnapshots = social,
                features: ProfileFeatures = features,
                phase: str = phase,
            ) -> ModuleRegistry:
                result = ModuleRegistry(
                    tmp_path,
                    services.settings,
                    services.recovery,
                    lambda _: [],
                    social=social,
                    profile_features=features,
                )
                if phase == "outage":
                    approval = result._approval(result.packages["my-profile"])
                    saved = social.scan.begin(OWNER, approval, now[0])
                    saved = social.scan.append(
                        saved, ([(700, 601, "Fixture Artist", frozenset({"Like"}))], None), now[0]
                    )
                    social.scan.publish(saved, now[0], frozenset({601}))
                    scan = social.scan.begin(OWNER, approval, now[0])
                    for start in range(1, 50_001, 100):
                        scan = social.scan.append(
                            scan,
                            (
                                [
                                    (item, 601, "Fixture Artist", frozenset({"Heart"}))
                                    for item in range(start, start + 100)
                                ],
                                start + 99,
                            ),
                            now[0],
                        )
                    assert scan.cursor == 50_000
                return result

            with (
                social.running(),
                features.lifecycle(),
                contextmanager(serve)(
                    tmp_path, fixtures=True, fixture_owner=OWNER, module_factory=registry
                ) as app,
            ):
                page = browser.new_page(
                    viewport={"width": width, "height": height},
                    color_scheme=theme,
                    locale="en-US",
                    extra_http_headers=app.headers,
                    service_workers="block",
                )
                page.on("pageerror", lambda err: errors.append(err.message))
                page.goto(app.url)
                navigation = page.get_by_role("navigation")
                if phase == "outage":
                    navigation.get_by_role("button", name="App Manager").click()
                    page.get_by_role("button", name="Enable My Profile").click()
                    page.get_by_role("button", name="Open My Profile").click()
                else:
                    navigation.get_by_role("button", name="My Profile", exact=True).click()
                expect(page.locator(".profile-metrics dd").first).to_have_text("1")
                expect(page.get_by_text("50,000 reacted works", exact=False)).to_be_visible()
                page.get_by_role("button", name="Resume Civitai import").click()
                if phase == "outage":
                    expect(page.get_by_text("did not finish", exact=False).first).to_be_visible()
                    expect(page.locator(".profile-metrics dd").first).to_have_text("1")
                    assert cursors == [50_000]
                else:
                    expect(page.locator(".profile-metrics dd").first).to_have_text("50,001")
                    value, _ = social.read(OWNER)
                    assert isinstance(value, PublishedSocial)
                    assert value.reactions == {"Dislike": 1, "Heart": 49_999, "Laugh": 1}
                    assert cursors == [50_000, 50_000] and social.read(OWNER + 1)[0] is None
                page.screenshot(path=shots / f"{phase}-{theme}-{width}.png", full_page=True)
                assert not errors
                page.close()
            now[0] += 61
        browser.close()
