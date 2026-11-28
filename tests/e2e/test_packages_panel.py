import base64
import hashlib
import io
import json
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import get_args

import httpx
import pytest
from conftest import serve
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core.app_catalog import AppCatalog
from discovery_core.app_packages import PackageManager
from discovery_core.main import LocalServices
from discovery_core.module_contracts import Permission
from discovery_core.modules import ModuleRegistry
from discovery_core.package_format import ReleaseReader
from discovery_core.state import Recovery, SettingsStore
from playwright.sync_api import expect, sync_playwright

DOWNLOAD = "https://github.com/example-org/fixture-app/releases/download/v1.1.0/package.cadapp"


def build(version: str, permissions: tuple[str, ...] = ("settings.write",)) -> bytes:
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        container.writestr(
            "app.json",
            json.dumps(
                {
                    "sdk": 1,
                    "id": "test-package",
                    "name": "Test Package",
                    "version": version,
                    "summary": "Synthetic local test app.",
                    "permissions": permissions,
                    "screen": [
                        {
                            "kind": "text",
                            "title": "Local preview",
                            "body": "Verified shell rendering.",
                        }
                    ],
                }
            ),
        )
    return payload.getvalue()


def test_unavailable_package_trust_blocks_activation_but_not_uninstall_in_browser(
    tmp_path: Path,
) -> None:
    seed = PackageManager(
        tmp_path,
        ModuleRegistry(
            tmp_path,
            SettingsStore(tmp_path / "settings.json"),
            Recovery(tmp_path / "boot-state.json"),
            lambda _: [],
        ),
    )
    payload = build("1.0.0")
    seed.install(payload, hashlib.sha256(payload).hexdigest(), "local file")
    seed.revocation_file.write_bytes(b"synthetic damage")
    seed.revocation_mirror.unlink()

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(tmp_path, services.settings, services.recovery, lambda _: [])

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": 768, "height": 1024}, extra_http_headers=app.headers
        )
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        expect(
            page.get_by_text("Local package security records could not be verified", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("button", name="Install or update package")).to_be_disabled()
        response = page.request.put(
            app.url + "/api/apps",
            headers={**app.headers, "Origin": app.url},
            data={"op": "enable", "app": "test-package", "permissions": ["settings.write"]},
        )
        assert response.status == 409
        page.get_by_role("button", name="Uninstall Test Package").click()
        expect(page.get_by_text("App uninstalled. Its settings were kept.")).to_be_visible()
        expect(page.get_by_role("button", name="Uninstall Test Package")).to_have_count(0)
        assert seed.revocation_file.read_bytes() == b"synthetic damage"
        assert not problems
        shots = Path("artifacts/p6/packages")
        shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=shots / "trust-unavailable-tablet.png", full_page=True)
        browser.close()


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_maximum_permission_manifest_grants_only_exact_consent_in_browser(
    tmp_path: Path, width: int, height: int
) -> None:
    choices = get_args(Permission)
    requested = choices[:15]
    payload = build("1.0.0", requested)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(tmp_path, services.settings, services.recovery, lambda _: [])

    with (
        contextmanager(serve)(
            tmp_path,
            fixtures=True,
            module_factory=registry,
            package_factory=lambda reg: PackageManager(tmp_path, reg),
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_label("Or choose a .cadapp file").set_input_files(
            {"name": "fixture.cadapp", "mimeType": "application/zip", "buffer": payload}
        )
        page.get_by_label("Package SHA-256").fill(hashlib.sha256(payload).hexdigest())
        page.get_by_role("button", name="Install or update package").click()
        enable = page.get_by_role("button", name="Enable Test Package")
        expect(enable).to_be_visible()
        for invalid in (requested[:-1], choices[:16], (*requested[:-1], choices[15])):
            reply = page.request.put(
                app.url + "/api/apps",
                headers={**app.headers, "Origin": app.url},
                data={"app": "test-package", "op": "enable", "permissions": invalid},
            )
            assert reply.status in (409, 422)
            expect(enable).to_be_visible()
        enable.click()
        opened = page.get_by_role("button", name="Open Test Package")
        expect(opened).to_be_visible()
        opened.click()
        expect(page.get_by_text("Verified shell rendering.")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        artifacts = Path("artifacts/p6/packages")
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=artifacts / f"exact-grant-{width}.png", full_page=True)
        browser.close()


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024), (390, 844)])
def test_package_manager_real_browser(tmp_path: Path, width: int, height: int) -> None:
    old, new = build("1.0.0"), build("1.1.0")
    calls = []

    def upstream(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == DOWNLOAD
        assert "authorization" not in request.headers
        calls.append(str(request.url))
        return httpx.Response(200, content=new)

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(tmp_path, services.settings, services.recovery, lambda _: [])

    def packages(reg: ModuleRegistry) -> PackageManager:
        return PackageManager(tmp_path, reg, ReleaseReader(httpx.MockTransport(upstream)))

    artifacts = Path("artifacts/p6/packages")
    artifacts.mkdir(parents=True, exist_ok=True)
    started = contextmanager(serve)
    with started(tmp_path, fixtures=True, module_factory=registry, package_factory=packages) as app:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                viewport={"width": width, "height": height},
                extra_http_headers=app.headers,
                service_workers="block",
            )
            errors: list[str] = []
            expected_rejection = [False]
            page.on("pageerror", lambda error: errors.append(error.message))
            page.on("requestfailed", lambda _request: errors.append("Browser network failure"))

            def response(status: int, url: str) -> None:
                if status >= 400 and not (
                    expected_rejection[0] and status == 409 and url.endswith("/api/packages")
                ):
                    errors.append(f"Unexpected status {status}")

            page.on("response", lambda res: response(res.status, res.url))
            page.goto(app.url)
            page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
            page.get_by_text("Manage packages and reviewed releases").click()
            expect(page.get_by_text("No signed catalog is available.", exact=False)).to_be_visible()
            page.get_by_label("Or choose a .cadapp file").set_input_files(
                {
                    "name": "fixture.cadapp",
                    "mimeType": "application/zip",
                    "buffer": old,
                }
            )
            digest = page.get_by_label("Package SHA-256")
            digest.fill(hashlib.sha256(old).hexdigest())
            page.get_by_role("button", name="Install or update package").click()
            expect(page.get_by_text("Test Package · 1.0.0 · Independent")).to_be_visible()
            page.get_by_role("button", name="Enable Test Package").click()
            page.get_by_role("button", name="Open Test Package").click()
            page.get_by_role("button", name="Compact cards").click()
            expect(page.get_by_role("button", name="Standard cards")).to_be_visible()
            page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
            page.get_by_label("Or choose a .cadapp file").set_input_files([])
            page.get_by_label("GitHub release asset URL").fill(DOWNLOAD)
            digest.fill("a" * 64)
            expected_rejection[0] = True
            page.get_by_role("button", name="Install or update package").click()
            expect(page.get_by_text("Package checksum did not match.")).to_be_visible()
            expected_rejection[0] = False
            expect(page.get_by_role("button", name="Open Test Package")).to_be_visible()
            digest.fill(hashlib.sha256(new).hexdigest())
            page.get_by_role("button", name="Install or update package").click()
            expect(page.get_by_text("Test Package · 1.1.0 · Independent")).to_be_visible()
            expect(page.get_by_role("button", name="Enable Test Package")).to_be_visible()
            page.screenshot(path=artifacts / f"managed-{width}.png", full_page=True)
            page.get_by_role("button", name="Rollback Test Package").click()
            expect(page.get_by_text("Previous version restored.", exact=False)).to_be_visible()
            expect(page.get_by_text("Test Package · 1.0.0 · Independent")).to_be_visible()
            page.get_by_role("button", name="Uninstall Test Package").click()
            expect(page.get_by_text("Its settings were kept.", exact=False)).to_be_visible()
            assert app.services.settings.read().modules["test-package"]["compact"]
            page.get_by_role("textbox", name="Type test-package", exact=False).fill("test-package")
            page.get_by_role("button", name="Delete settings for test-package").click()
            expect(page.get_by_text("retained settings were deleted.", exact=False)).to_be_visible()
            assert not app.services.settings.read().modules
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert len(calls) == 2 and not errors
            browser.close()


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_signed_reviewed_store_entry_does_not_enable_automatically(
    tmp_path: Path, width: int, height: int
) -> None:
    asset = build("1.1.0")
    private = Ed25519PrivateKey.generate()
    now = int(time.time())
    payload = json.dumps(
        {
            "version": 1,
            "issued_at": now - 1,
            "expires_at": now + 3600,
            "releases": [
                {
                    "app": "test-package",
                    "name": "Test Package",
                    "version": "1.1.0",
                    "url": DOWNLOAD,
                    "sha256": hashlib.sha256(asset).hexdigest(),
                }
            ],
        }
    ).encode()
    source = tmp_path / "store.json"
    source.write_text(
        json.dumps(
            {
                "payload": base64.b64encode(payload).decode(),
                "signature": base64.b64encode(private.sign(payload)).decode(),
            }
        ),
        encoding="utf-8",
    )
    catalog = AppCatalog(
        source, tmp_path / "store-receipt.json", private.public_key().public_bytes_raw()
    )

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(tmp_path, services.settings, services.recovery, lambda _: [])

    def packages(reg: ModuleRegistry) -> PackageManager:
        return PackageManager(
            tmp_path,
            reg,
            ReleaseReader(
                httpx.MockTransport(
                    lambda _: httpx.Response(200, content=asset),
                )
            ),
            catalog,
        )

    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, module_factory=registry, package_factory=packages
        ) as app,
        sync_playwright() as playwright,
    ):
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, extra_http_headers=app.headers
        )
        page.goto(app.url)
        page.get_by_role("navigation").get_by_role("button", name="App Manager").click()
        page.get_by_text("Manage packages and reviewed releases").click()
        page.get_by_role("button", name="Install reviewed Test Package").click()
        expect(page.get_by_text("Test Package · 1.1.0 · Reviewed")).to_be_visible()
        expect(page.get_by_role("button", name="Enable Test Package")).to_be_visible()
        expect(page.get_by_role("button", name="Open Test Package")).to_have_count(0)
        page.get_by_role(
            "button", name="Automatically stage reviewed updates for Test Package"
        ).click()
        expect(page.get_by_text("Automatic staging is on.", exact=False)).to_be_visible()
        artifacts = Path("artifacts/p6/packages")
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=artifacts / f"reviewed-{width}.png", full_page=True)
        browser.close()
