import os
import re
import socket
import sqlite3
import subprocess  # noqa: S404
import sys
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import bind_browser_port
from discovery_core.archive import Archive
from discovery_core.main import resolve_startup_settings
from discovery_core.state import CorePreferences, SettingsStore
from gallery_fixture import gallery_fixture
from playwright.sync_api import expect, sync_playwright

from scripts.verification_process import PROCESS_GROUP_FLAGS


def child_environment() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}


@contextmanager
def cli_server(root: Path, port: int, receipt: Path) -> Iterator[str]:
    url = f"http://127.0.0.1:{port}"
    command = (
        getattr(sys, "_base_executable", sys.executable),
        "-s",
        "-m",
        "discovery_core.main",
        "--data-dir",
        str(root),
        "--port",
        str(port),
    )
    with receipt.open("wb") as output:
        child = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            env=child_environment(),
            creationflags=PROCESS_GROUP_FLAGS,
        )
        try:
            deadline = time.monotonic() + 8
            with httpx.Client(base_url=url, timeout=0.5, trust_env=False) as client:
                while child.poll() is None and time.monotonic() < deadline:
                    try:
                        if client.get("/healthz").json() == {"status": "ok"}:
                            break
                    except httpx.HTTPError, ValueError:
                        pass
                    time.sleep(0.05)
                else:
                    phase = (
                        "still running" if child.poll() is None else f"exited {child.returncode}"
                    )
                    raise AssertionError(
                        f"The isolated CLI did not start before its deadline ({phase}, "
                        f"{receipt.stat().st_size} startup bytes recorded)."
                    )
            yield url
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=3)


@pytest.mark.parametrize("damage", ["mid-page", "wal-header", "zero-length"])
def test_cli_detects_archive_damage_without_opening_evidence(tmp_path: Path, damage: str) -> None:
    root = tmp_path / "live"
    root.mkdir()
    target = root / "archive.sqlite"
    if damage == "zero-length":
        target.touch()
    else:
        source = Archive(tmp_path / "source.sqlite")
        with source.write() as db:
            db.execute("""WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<4000)
                INSERT INTO metadata(id, created_ms, creator, media_type, rating, availability,
                reactions, model_versions, stats, provenance, observed_at)
                SELECT i, i, printf('%0800d',i), 'image', 1, 'available', 0, '[]', '{}', 'fixture', 1 FROM seq""")
        with closing(sqlite3.connect(source.path)) as keeper:
            keeper.execute("SELECT COUNT(*) FROM metadata").fetchone()
            if damage == "wal-header":
                with source.write() as db:
                    db.execute("UPDATE metadata SET creator='Saved only in WAL' WHERE id < 300")
                for suffix in ("-wal", "-shm"):
                    target.with_name(target.name + suffix).write_bytes(
                        source.path.with_name(source.path.name + suffix).read_bytes()
                    )
            sample = source.path.read_bytes()
            assert len(sample) > 131_072
            if damage == "mid-page":
                target.write_bytes(sample[:40_960] + bytes(81_920) + sample[122_880:])
            else:
                target.write_bytes(b"broken sqlite header" + sample[20:])
    evidence = {p.name: p.read_bytes() for p in root.glob("archive.sqlite*")}
    with socket.socket() as incoming:
        port = bind_browser_port(incoming)
    with cli_server(root, port, tmp_path / "child.log") as address:
        with httpx.Client(base_url=address, timeout=4, trust_env=False) as client:
            assert client.get("/api/bootstrap").json()["archiveRecovery"] is True
            assert client.get("/api/data").status_code == 401
        assert {p.name: p.read_bytes() for p in root.glob("archive.sqlite*")} == evidence
    assert {p.name: p.read_bytes() for p in root.glob("archive.sqlite*")} == evidence


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_only_loopback_recovery_opens_until_settings_are_restored_and_restarted(
    tmp_path: Path, width: int, height: int, theme: Literal["dark", "light"]
) -> None:
    root = tmp_path / "local"
    root.mkdir()
    archive = gallery_fixture(root)
    before = archive.path.read_bytes()
    settings = root / "settings.json"
    invalid = b'{"core":"private diagnostic canary"'
    settings.write_bytes(invalid)
    existing = {file.name for file in root.iterdir()}
    plan = resolve_startup_settings(SettingsStore(settings), None)
    assert plan.recovery and plan.port == CorePreferences().port
    with socket.socket() as incoming:
        port = bind_browser_port(incoming)
    shots = Path("artifacts/foundation/settings-startup/captures")
    shots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height}, color_scheme=theme, service_workers="block"
        )
        issues: list[str] = []
        page.on("pageerror", lambda error: issues.append(error.message))
        with cli_server(root, port, tmp_path / "recovery-receipt.log") as url:
            page.goto(url)
            expect(page.get_by_role("heading", name="Settings need recovery")).to_be_visible()
            expect(page.locator("html")).to_have_css(
                "background-color", "rgb(14, 13, 23)" if theme == "dark" else "rgb(239, 245, 247)"
            )
            expect(
                page.get_by_text("Sign-in and collection are paused.", exact=False)
            ).to_be_visible()
            expect(page.get_by_role("button", name="Sign in with Civitai")).to_be_hidden()
            expect(page.get_by_role("button", name="Account menu")).to_be_hidden()
            expect(page.get_by_role("button", name="App Manager")).to_be_hidden()
            assert page.request.get(f"{url}/api/settings").status == 401
            assert page.request.get(f"{url}/api/data").status == 401
            assert page.request.post(f"{url}/api/auth/start", headers={"Origin": url}).status == 404
            assert settings.read_bytes() == invalid and archive.path.read_bytes() == before
            assert {item.name for item in root.iterdir()} - existing <= {"server.lock"}
            assert "private diagnostic canary" not in page.content()
            page.screenshot(path=shots / f"recovery-{width}.png")
            settings.write_text('{"core":{"collection_auto":false}}', encoding="utf-8")
            page.reload()
            expect(page.get_by_role("heading", name="Settings need recovery")).to_be_visible()

        with cli_server(root, port, tmp_path / "ordinary-receipt.log") as url:
            page.goto(url)
            expect(page.get_by_role("heading", name="Sign in to get started")).to_be_visible()
            expect(page.get_by_role("heading", name="Settings need recovery")).to_be_hidden()
            expect(page.get_by_text(re.compile("The installer has not configured"))).to_be_visible()
            assert SettingsStore(settings).read().core.collection_auto is False and not issues
            page.screenshot(path=shots / f"restarted-{width}.png")
        browser.close()


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_corrupt_optional_store_keeps_core_up_without_exposing_its_data(
    tmp_path: Path, width: int, height: int
) -> None:
    root = tmp_path / "local"
    root.mkdir()
    archive = gallery_fixture(root)
    before = archive.path.read_bytes()
    optional = root / "gallery-seen.sqlite"
    unreadable = b"synthetic unreadable auxiliary store"
    optional.write_bytes(unreadable)
    with socket.socket() as incoming:
        port = bind_browser_port(incoming)
    shots = Path("artifacts/foundation/settings-startup/captures")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        cli_server(root, port, tmp_path / "auxiliary-receipt.log") as url,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(url)
        expect(
            page.get_by_text("An optional local store could not be opened", exact=False)
        ).to_be_visible()
        assert page.request.get(f"{url}/api/data").status == 401
        assert page.request.get(f"{url}/api/apps").status == 401
        assert unreadable.decode() not in page.content()
        assert optional.read_bytes() == unreadable and archive.path.read_bytes() == before
        page.screenshot(path=shots / f"auxiliary-recovery-{width}.png")
        browser.close()
    assert optional.read_bytes() == unreadable


def test_corrupt_primary_archive_cli_reports_recovery_without_disclosing_bytes(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "archive.sqlite"
    prior = b"private-synthetic-archive-bytes"
    archive.write_bytes(prior)
    with socket.socket() as incoming:
        port = bind_browser_port(incoming)
    with (
        cli_server(tmp_path, port, tmp_path / "primary-receipt.log") as url,
        httpx.Client(base_url=url, timeout=5, trust_env=False) as client,
    ):
        response = client.get("/api/bootstrap")
        assert response.status_code == 200 and response.json()["archiveRecovery"] is True
        assert prior.decode() not in response.text
        assert client.get("/api/data").status_code == 401
    assert archive.read_bytes() == prior


def test_remote_launch_refuses_unreadable_settings_without_disclosing_them(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    invalid = b'{"core":"private diagnostic canary"'
    path.write_bytes(invalid)
    launch = subprocess.run(  # noqa: S603
        (
            getattr(sys, "_base_executable", sys.executable),
            "-s",
            "-m",
            "discovery_core.main",
            "--data-dir",
            str(tmp_path),
            "--public-origin",
            "https://recovery-probe.invalid",
        ),
        capture_output=True,
        text=True,
        timeout=7,
        check=False,
        env=child_environment(),
    )
    assert launch.returncode == 2
    assert "Launch on loopback to recover locally." in launch.stderr
    assert "private diagnostic canary" not in launch.stderr and str(tmp_path) not in launch.stderr
    assert path.read_bytes() == invalid and not (tmp_path / "archive.sqlite").exists()
