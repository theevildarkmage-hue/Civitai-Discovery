from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
from conftest import serve
from discovery_core.archive_gallery import ArchiveGallery
from discovery_core.community import Community
from discovery_core.community_wire import CommunityArt, EdgeOperation
from discovery_core.identity_http import BrowserIdentity
from discovery_core.main import LocalServices
from discovery_core.module_contracts import ModuleCommand
from discovery_core.modules import ModuleRegistry
from discovery_core.state import CoreSettingsUpdate
from gallery_fixture import gallery_fixture
from identity_harness import MEMBER, ProviderFixture
from playwright.sync_api import Route, expect, sync_playwright

ARTIFACTS = Path("artifacts/foundation/workspace-startup")


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_damaged_boot_receipt_opens_diagnostics_without_allowing_override(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    receipt = tmp_path / "boot-state.json"
    saved = b'{"bad":"synthetic receipt detail"'
    receipt.write_bytes(saved)
    with contextmanager(serve)(tmp_path, fixtures=True) as app, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Diagnostics", exact=True).click()
        expect(
            page.get_by_text("The saved boot receipt could not be read", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("button", name="Turn off Safe Mode")).to_be_disabled()
        expect(page.get_by_text("synthetic receipt detail", exact=False)).to_have_count(0)
        assert not errors
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=ARTIFACTS / f"damaged-boot-{width}.png")
        browser.close()
    assert receipt.read_bytes() == saved


class EmptyCommunity:
    def __init__(self) -> None:
        self.reads: list[EdgeOperation] = []

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        assert owner == MEMBER
        self.reads.append(operation)
        if operation == "status":
            assert not fields
            return {
                "member": {"id": MEMBER},
                "development": False,
                "quota": {"used": 0, "limit": 3, "resetsAt": "2026-11-30T00:00:00Z"},
                "beta": {"available": True, "accessMode": "public", "submissions": False},
            }
        assert operation == "gallery" and fields["cursor"] is None
        return {"feedVersion": 3, "items": [], "nextCursor": None}

    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        raise AssertionError("An empty feed must not request any provider artwork.")


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_authorized_startup_recovery_and_saved_tab_precedence(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.write() as db:
        db.execute("UPDATE metadata SET thumbnail=NULL")
    for name in ("community", "daily-gallery"):
        manifest = tmp_path / f"modules/{name}/app.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(Path(f"modules/{name}/app.json").read_bytes())
    backend = EmptyCommunity()
    community = Community(backend, backend)

    def registry(services: LocalServices) -> ModuleRegistry:
        services.settings.update_core(
            CoreSettingsUpdate.model_validate({"revision": 0, "values": {"theme": theme}})
        )
        modules = ModuleRegistry(
            tmp_path,
            services.settings,
            services.recovery,
            lambda _: [],
            ArchiveGallery(archive),
            community=community,
        )
        for name in modules.packages:
            package = modules.packages[name]
            modules.apply(
                ModuleCommand.model_validate(
                    {"app": name, "op": "enable", "permissions": tuple(package.permissions)}
                )
            )
        return modules

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=MEMBER, module_factory=registry
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        # Invert the OS theme so the first visible screen must use ready core settings.
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme="light" if theme == "dark" else "dark",
            extra_http_headers=app.headers,
            service_workers="block",
        )
        failures: list[str] = []
        held: list[Route] = []
        galleries: list[str] = []
        writes: list[str] = []
        page.on("pageerror", lambda error: failures.append(error.message))
        page.on(
            "request",
            lambda req: (
                writes.append(req.url)
                if req.method != "GET" and "/api/app-community" in req.url
                else galleries.append(req.url)
                if "/api/app-gallery?" in req.url
                else None
            ),
        )

        def safe_boundary(route: Route) -> None:
            if route.request.url.startswith(app.url + "/"):
                route.continue_()
            else:
                failures.append("Unexpected outbound request")
                route.abort()

        page.route("**/*", safe_boundary)
        page.route("**/api/settings", lambda route: held.append(route), times=1)
        with page.expect_request("**/api/settings"):
            page.goto(app.url, wait_until="domcontentloaded")
        expect(page.get_by_text("Connecting to the local server", exact=False)).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        assert len(held) == 1 and not backend.reads
        held[0].continue_()
        nav = page.get_by_role("navigation", name="Workspace")
        team = nav.get_by_role("button", name="Community", exact=True)
        daily = nav.get_by_role("button", name="Daily Gallery", exact=True)
        expect(team).to_have_attribute("aria-current", "page")
        expect(page.get_by_text("0 of 3 recommendations used", exact=False)).to_be_visible()
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        assert backend.reads == ["status", "gallery"] and not galleries
        page.screenshot(path=ARTIFACTS / f"fresh-{theme}-{width}.png")

        daily.click()
        expect(page.locator(".artist-card").first).to_be_visible()
        page.reload()
        expect(daily).to_have_attribute("aria-current", "page")
        expect(page.locator(".artist-card").first).to_be_visible()
        assert backend.reads == ["status", "gallery"]

        page.evaluate("sessionStorage.setItem('discovery-page','invalid-view')")
        page.reload()
        expect(team).to_have_attribute("aria-current", "page")
        expect(page.get_by_text("0 of 3 recommendations used", exact=False)).to_be_visible()

        modules = app.services.modules
        assert modules is not None
        modules.community = None
        page.reload()
        expect(daily).to_have_attribute("aria-current", "page")
        assert backend.reads == ["status", "gallery"] * 2
        modules.community = community

        team.click()
        expect(page.get_by_text("0 of 3 recommendations used", exact=False)).to_be_visible()
        app.services.recovery.set_safe_mode(True)
        page.reload()
        expect(page.get_by_role("heading", name="Diagnostics")).to_be_visible()
        expect(page.get_by_text("Safe Mode is on.", exact=False)).to_be_visible()
        expect(team).to_have_count(0)
        page.screenshot(path=ARTIFACTS / f"safe-mode-{theme}-{width}.png")
        page.get_by_role("button", name="Turn off Safe Mode").click()
        expect(page.get_by_text("Safe Mode is off.", exact=False)).to_be_visible()
        page.reload()
        expect(page.get_by_role("heading", name="Diagnostics")).to_be_visible()

        nav.get_by_role("button", name="App Manager").click()
        page.get_by_role("button", name="Disable Community").click()
        expect(team).to_have_count(0)
        count = len(backend.reads)
        page.evaluate(
            "sessionStorage.setItem('discovery-page','apps');"
            "sessionStorage.setItem('discovery-app','community')"
        )
        page.reload()
        expect(daily).to_have_attribute("aria-current", "page")
        assert len(backend.reads) == count and not writes and not failures
        browser.close()


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_signed_out_startup_progress_errors_and_dismissal(
    tmp_path: Path, width: int, height: int
) -> None:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    identity = ProviderFixture()
    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=False,
            identity_factory=lambda callback: BrowserIdentity(
                identity.build(tmp_path, callback), secure=False
            ),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        held: list[Route] = []
        protected: list[str] = []
        page.route("**/api/auth/start", lambda route: held.append(route), times=1)
        page.on(
            "request", lambda req: protected.append(req.url) if "/api/apps" in req.url else None
        )
        page.goto(app.url + "/?signin=failed&layout=stacked")
        expect(page.get_by_role("heading", name="Sign in to get started")).to_be_visible()
        expect(page.get_by_role("navigation")).to_have_count(0)
        dismiss = page.get_by_role("button", name="Dismiss sign-in error")
        signin = page.get_by_role("button", name="Sign in with Civitai")
        expect(page.get_by_text("Sign-in did not complete. Try again.")).to_be_visible()
        page.screenshot(path=ARTIFACTS / f"sign-in-failure-{width}.png")
        dismiss.click()
        expect(signin).to_be_focused()
        expect(dismiss).to_be_hidden()
        assert page.url.endswith("/?layout=stacked")
        with page.expect_request("**/api/auth/start"):
            signin.click()
        expect(signin).to_be_disabled()
        expect(page.get_by_text("Opening Civitai sign-in", exact=False)).to_be_visible()
        assert len(held) == 1
        page.screenshot(path=ARTIFACTS / f"sign-in-progress-{width}.png")
        held[0].fulfill(status=503, json={"detail": "Civitai sign-in could not start."})
        expect(dismiss).to_be_visible()
        expect(signin).to_be_enabled()
        expect(page.get_by_text("Civitai sign-in could not start.")).to_be_visible()
        dismiss.click()
        expect(signin).to_be_focused()
        assert not protected
        browser.close()
