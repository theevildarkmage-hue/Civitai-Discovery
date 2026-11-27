"""Prove installed native versions and rollback on an owned loopback process."""

import argparse
import base64
import hashlib
import json
import secrets
import socket
import subprocess  # noqa: S404
import sys
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.core_release import RELEASE_CONTEXT, CoreAsset, CoreRelease
from discovery_core.core_update_activation import CoreActivation
from discovery_core.core_update_checks import CheckReceipt
from discovery_core.core_update_command import native_platform
from discovery_core.core_update_source import MANIFEST, LocalReleaseSource
from discovery_core.core_update_stage import IDENTITY_FILE, InstallIdentity, stage_release
from playwright.sync_api import expect, sync_playwright


def describe(path: Path) -> CoreRelease:
    with zipfile.ZipFile(path) as parcel:
        build = InstallIdentity.model_validate_json(parcel.read(IDENTITY_FILE))
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return CoreRelease(
        product=build.product,
        version=build.version,
        channel=build.channel,
        tag=build.tag,
        source_commit=build.source_commit,
        assets=(
            CoreAsset(
                platform=build.platform, name=path.name, sha256=digest, size=path.stat().st_size
            ),
        ),
    )


def receipt(key: Ed25519PrivateKey, *releases: CoreRelease) -> bytes:
    now = int(time.time())
    source = json.dumps(
        {
            "schema": 1,
            "issued_at": now - 1,
            "expires_at": now + 600,
            "releases": [item.model_dump(mode="json") for item in releases],
        }
    ).encode()
    return json.dumps(
        {
            "payload": base64.b64encode(source).decode(),
            "signature": base64.b64encode(key.sign(RELEASE_CONTEXT + source)).decode(),
        }
    ).encode()


def local_port() -> int:
    with socket.socket() as sock:
        for _ in range(64):
            port = 49152 + secrets.randbelow(16384)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("No owned loopback port is available.")


@contextmanager
def launch(
    root: Path, source: Path, port: int, version: str, *, initialize: bool = False
) -> Iterator[str]:
    url = f"http://127.0.0.1:{port}"
    exe = [sys.executable, "-m", "discovery_core.core_update_command"]
    command = (
        *exe,
        "--install-dir",
        str(root / "install"),
        "--data-dir",
        str(root / "state"),
        "--release-dir",
        str(source),
        "--release-key",
        str(root / "trusted.pub"),
        *(("--install-version", version) if initialize else ()),
        "--",
        "--port",
        str(port),
    )
    with (root / f"launch-{version}.log").open("wb") as log:
        process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        try:
            with httpx.Client(base_url=url, timeout=0.5, trust_env=False) as client:
                deadline = time.monotonic() + 40
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        reply = client.get("/api/bootstrap")
                        if reply.status_code == 200 and reply.json().get("build") == {
                            "version": version,
                            "channel": "stable",
                        }:
                            break
                    except httpx.HTTPError, ValueError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"The owned native {version} listener did not become ready.")
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(4)
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                with socket.socket() as probe:
                    probe.settimeout(0.1)
                    if probe.connect_ex(("127.0.0.1", port)) != 0:
                        break
                time.sleep(0.05)
            else:
                raise RuntimeError("The owned app listener survived its launcher.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stable", type=Path)
    parser.add_argument("upgrade", type=Path)
    parser.add_argument("--screenshots", type=Path, required=True)
    args = parser.parse_args()
    old_path, new_path = args.stable.resolve(), args.upgrade.resolve()
    if old_path.parent != new_path.parent:
        parser.error("Put the two locally built artifacts in the same release directory.")
    old, new = describe(old_path), describe(new_path)
    if old.channel != "stable" or new.channel != "stable" or old.version == new.version:
        parser.error("Supply an installed stable artifact and a distinct stable update.")
    key = Ed25519PrivateKey.generate()
    signed = receipt(key, old, new)
    args.screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="discovery-update-") as temporary, sync_playwright() as play:
        root = Path(temporary)
        data, releases = root / "state", root / "source"
        data.mkdir()
        releases.mkdir()
        (root / "trusted.pub").write_bytes(key.public_key().public_bytes_raw())
        (releases / MANIFEST).write_bytes(signed)
        for path in (old_path, new_path):
            with path.open("rb") as source, (releases / path.name).open("xb") as out:
                while chunk := source.read(64 * 1024):
                    out.write(chunk)
        settings = data / "settings.json"
        original = b'{"core":{"collection_auto":false,"check_for_updates":true}}'
        settings.write_bytes(original)
        archive = Archive(data / "archive.sqlite")
        coverage = Window.on(date(2026, 1, 12), "morning")
        archive.queue([coverage])
        with archive.write() as db:
            db.execute(
                UPSERT,
                Artwork(21, coverage.start_ms + 1, "Isolated Creator").columns("synthetic", 1),
            )
        saved = archive.overview()
        coordinator = CoreActivation(root / "install", data, key.public_key(), native_platform())
        port = local_port()
        browser = play.chromium.launch()
        try:
            checkpoint = root / "install/core-check.json"
            with launch(root, releases, port, old.version, initialize=True) as url:
                page = browser.new_page(
                    viewport={"width": 1440, "height": 900}, color_scheme="dark"
                )
                page.goto(url)
                expect(page.locator("#app-version")).to_have_text(old.version)
                expect(page.locator("html")).to_have_css("background-color", "rgb(14, 13, 23)")
                expect(page.get_by_text("Unofficial companion · Stable release")).to_be_visible()
                assert page.request.get(url + "/api/core-update").status == 401
                page.screenshot(path=args.screenshots / "installed-desktop-dark.png")
                page.close()
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if (
                        checkpoint.is_file()
                        and CheckReceipt.model_validate_json(checkpoint.read_bytes()).verified
                    ):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError(
                        "The installed core never completed its automatic update check."
                    )
                first_check = checkpoint.read_bytes()

            local = LocalReleaseSource(releases)
            with local.asset(new.assets[0]) as blocks:
                staged = stage_release(root / "install/versions", new, new.assets[0], blocks)
            stored = staged / "release.zip"
            coordinator.schedule(signed, new.assets[0].sha256)
            with stored.open("r+b") as altered:
                altered.write(b"corrupt")
            with launch(root, releases, port, old.version) as url:
                assert coordinator.status().outcome == "rolled-back"
                assert coordinator.identity(coordinator.status().active)[0].version == old.version
                assert settings.read_bytes() == original
                time.sleep(5)
                assert checkpoint.read_bytes() == first_check

            with new_path.open("rb") as source, stored.open("wb") as out:
                while chunk := source.read(64 * 1024):
                    out.write(chunk)
            coordinator.schedule(signed, new.assets[0].sha256)
            with launch(root, releases, port, new.version) as url:
                page = browser.new_page(
                    viewport={"width": 768, "height": 1024}, color_scheme="light"
                )
                page.goto(url)
                expect(page.locator("#app-version")).to_have_text(new.version)
                expect(page.locator("html")).to_have_css("background-color", "rgb(239, 245, 247)")
                expect(page.get_by_text("Unofficial companion · Stable release")).to_be_visible()
                assert coordinator.status().outcome == "installed"
                assert settings.read_bytes() == original
                page.screenshot(path=args.screenshots / "updated-tablet-light.png")
                page.close()
            with launch(root, releases, port, new.version):
                assert coordinator.status().active.digest == new.assets[0].sha256
                assert archive.overview() == saved
                with archive.connection() as db:
                    rows = db.execute("SELECT id,creator FROM metadata")
                    assert [tuple(row) for row in rows] == [(21, "Isolated Creator")]
                    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            browser.close()
    print(
        "Verified native install, corrupt-package rollback, stable upgrade, restart and listener cleanup."
    )


if __name__ == "__main__":
    main()
