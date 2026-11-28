import base64
import hashlib
import json
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Literal

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core.core_release import RELEASE_CONTEXT, CoreRelease
from discovery_core.core_update_activation import CoreActivation
from discovery_core.core_update_checks import CoreUpdateChecks
from discovery_core.core_update_source import MANIFEST, LocalReleaseSource
from discovery_core.core_updates import CoreUpdates
from discovery_core.state import SettingsStore
from gallery_fixture import gallery_fixture
from playwright.sync_api import expect, sync_playwright
from test_local_close_browser import owned


def manifest(key: Ed25519PrivateKey, *items: CoreRelease, issued: int = 100) -> bytes:
    body = json.dumps(
        {
            "schema": 1,
            "issued_at": issued,
            "expires_at": 250,
            "releases": [item.model_dump(mode="json") for item in items],
        }
    ).encode()
    return json.dumps(
        {
            "payload": base64.b64encode(body).decode(),
            "signature": base64.b64encode(key.sign(RELEASE_CONTEXT + body)).decode(),
        }
    ).encode()


def package(version: str) -> tuple[CoreRelease, bytes]:
    binary = BytesIO()
    core = {
        "product": "civitai-discovery",
        "version": version,
        "channel": "stable",
        "tag": f"v{version}",
        "source_commit": "a" * 40,
    }
    platform = "windows-x64"
    with zipfile.ZipFile(binary, "w") as zipped:
        zipped.writestr(
            "release-identity.json",
            json.dumps({**core, "schema": 1, "platform": platform, "source_dirty": False}),
        )
        zipped.writestr("runtime/discovery.exe", b"isolated signed package marker")
    payload = binary.getvalue()
    asset = {
        "platform": platform,
        "name": f"civitai-discovery-{version}-{platform}.zip",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size": len(payload),
    }
    return CoreRelease.model_validate({**core, "assets": (asset,)}), payload


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_settings_checks_and_stages_only_signed_core_updates(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    archive = gallery_fixture(data)
    archived = archive.path.read_bytes()
    settings = SettingsStore(data / "settings.json")
    source_root = tmp_path / "releases"
    source_root.mkdir()
    source = LocalReleaseSource(source_root)
    private = Ed25519PrivateKey.generate()
    verify = private.public_key()
    old, _ = package("4.0.0")
    new, payload = package("4.0.1")
    boot = CoreActivation(tmp_path / "install", data, verify, "windows-x64", lambda: 150)
    boot.initialize(manifest(private, old), old.assets[0].sha256)
    (source_root / MANIFEST).write_bytes(manifest(private, old))
    checks = CoreUpdateChecks(
        tmp_path / "install/core-check.json",
        verify,
        source.manifest,
        "4.0.0",
        "stable",
        "windows-x64",
        lambda: 150,
    )
    updater = CoreUpdates(boot, checks, source, lambda: settings.read().core.check_for_updates)
    endpoint = "/api/core-update"
    with owned(data, updates=updater) as (url, headers, server), sync_playwright() as play:
        with httpx.Client(base_url=url, timeout=3, trust_env=False) as request:
            assert request.get(endpoint).status_code == 401
            assert (
                request.put(
                    endpoint,
                    headers={**headers, "Origin": "https://untrusted.invalid"},
                    json={"action": "check"},
                ).status_code
                == 403
            )
            assert (
                request.put(
                    endpoint,
                    headers={**headers, "Origin": url},
                    json={"action": "check", "path": "untrusted"},
                ).status_code
                == 422
            )
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=headers,
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        automatic = page.get_by_role("checkbox", name="Check for application updates automatically")
        expect(automatic).to_be_checked()
        automatic.uncheck()
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        assert settings.read().core.check_for_updates is False
        page.reload()
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        expect(automatic).not_to_be_checked()
        page.get_by_text("Check and install updates", exact=True).click()
        scoped = page.get_by_role("group", name="Application updates")
        expect(scoped.get_by_role("status")).to_have_text(
            "Application update checks are turned off."
        )
        check = scoped.get_by_role("button", name="Check now")
        expect(check).to_be_disabled()
        automatic.check()
        page.get_by_role("button", name="Save settings").click()
        expect(check).to_be_enabled()
        check.click()
        expect(scoped.get_by_role("status")).to_have_text("4.0.0 is up to date.")
        (source_root / MANIFEST).write_bytes(manifest(private, old, new))
        check.click()
        expect(scoped.get_by_role("status")).to_contain_text("could not be verified")
        # Re-publishing valid metadata uses a new signed issued-at timestamp.
        (source_root / MANIFEST).write_bytes(manifest(private, old, new, issued=120))
        check.click()
        expect(scoped.get_by_role("status")).to_contain_text("4.0.1 is available")
        asset = source_root / new.assets[0].name
        asset.write_bytes(b"x" + payload[1:])
        scoped.get_by_role("button", name="Download update").click()
        expect(scoped.get_by_role("status")).to_contain_text("could not be verified")
        assert boot.status().phase == "idle" and archive.path.read_bytes() == archived
        asset.write_bytes(payload)
        page.clock.install()
        with page.expect_response(
            lambda response: response.url == url + endpoint and response.request.method == "PUT"
        ) as download:
            scoped.get_by_role("button", name="Download update").click()
        assert download.value.status == 202 and download.value.json() == {"started": True}
        worker = updater.worker
        assert worker is not None
        worker.join(10)
        assert not worker.is_alive(), "The signed package staging worker did not finish"
        assert updater.status()["ready"] is True
        page.clock.fast_forward(501)
        expect(scoped.get_by_role("status")).to_contain_text("verified and ready")
        shots = Path("artifacts/foundation/core-update-browser")
        shots.mkdir(parents=True, exist_ok=True)
        scoped.evaluate("node => node.scrollIntoView({block: 'center'})")
        page.screenshot(path=shots / f"staged-{theme}-{width}.png")
        scoped.get_by_role("button", name="Install update").click()
        dialog = page.get_by_role("dialog", name="Install the verified application update")
        dialog.get_by_role("button", name="Cancel").click()
        assert boot.status().phase == "idle" and server.is_alive()
        scoped.get_by_role("button", name="Install update").click()
        with page.expect_response(url + endpoint) as response:
            dialog.get_by_role("button", name="Install and restart").click()
        assert response.value.json() == {"restarting": True}
        expect(scoped.get_by_role("status")).to_contain_text("Discovery is restarting")
        server.join(5)
        assert not server.is_alive() and not errors
    assert (
        boot.status().phase == "scheduled" and boot.status().active.digest == old.assets[0].sha256
    )
    assert archive.path.read_bytes() == archived and settings.read().core.check_for_updates is True
