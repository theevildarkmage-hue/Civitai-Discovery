import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from conftest import bind_browser_port
from discovery_core.civitai_gateway import Page as ArchivePage
from discovery_core.core_updates import CoreUpdates
from discovery_core.data_http import DataServices
from discovery_core.identity import SessionState
from discovery_core.main import LocalServices, build_local_server, create_app
from discovery_core.network import NetworkPolicy
from discovery_core.state import CaptureUpdate
from fastapi import Request
from fastapi.testclient import TestClient
from gallery_fixture import gallery_fixture
from playwright.sync_api import expect, sync_playwright


@contextmanager
def owned(
    root: Path,
    *,
    capture: tuple[threading.Event, threading.Event] | None = None,
    updates: CoreUpdates | None = None,
) -> Iterator[tuple[str, dict[str, str], threading.Thread]]:
    ticket = secrets.token_urlsafe(32)

    def fixture_session(request: Request) -> bool | SessionState:
        if not secrets.compare_digest(request.headers.get("x-test-session", ""), ticket):
            return False
        return SessionState(True, "unavailable", owner_id=7)

    with socket.socket() as stream:
        port = bind_browser_port(stream)
        network = NetworkPolicy.loopback(port)
        services = replace(
            LocalServices.from_root(root, network), authorize=fixture_session, core_updates=updates
        )
        data = None
        if capture is not None:
            entered, canceled = capture
            services.settings.update_capture(
                CaptureUpdate.model_validate(
                    {
                        "revision": 0,
                        "values": {
                            "enabled": False,
                            "hours": 12,
                            "coverage": "safe",
                            "minute": None,
                        },
                    }
                )
            )

            def fetch(_: int, _cursor: str | None, stop: threading.Event) -> ArchivePage:
                entered.set()
                assert stop.wait(10)
                canceled.set()
                return ArchivePage((), None)

            data = DataServices(root, services.settings, lambda: (7, "fixture-close-grant"), fetch)
            services = replace(services, data=data)
        services.recovery.begin()
        server = build_local_server(services, port)

        def run() -> None:
            with data.running() if data is not None else nullcontext():
                server.run(sockets=[stream])

        runner = threading.Thread(target=run, daemon=True)
        runner.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started and runner.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{port}", {"x-test-session": ticket}, runner
        finally:
            server.should_exit = True
            runner.join(10)
            assert not runner.is_alive()
            services.recovery.finish()


@pytest.mark.parametrize("mode", ["tls", "proxy", "recovery"])
def test_remote_and_recovery_surfaces_cannot_close_the_runtime(tmp_path: Path, mode: str) -> None:
    origin = {
        "recovery": "http://127.0.0.1:50090",
        "tls": "https://private.test:50090",
        "proxy": "https://private.test",
    }[mode]
    network = (
        NetworkPolicy.loopback(50090)
        if mode == "recovery"
        else NetworkPolicy.remote(origin, tls=mode == "tls", port=50090)
    )
    callbacks: list[str] = []
    services = replace(
        LocalServices.from_root(tmp_path, network),
        authorize=lambda _: SessionState(True, "online", owner_id=7),
        settings_recovery=mode == "recovery",
        close_server=lambda: callbacks.append("close"),
    )
    with TestClient(create_app(services), base_url=origin) as client:
        assert "canCloseLocalApp" not in client.get("/api/bootstrap").json()
        assert (
            client.put(
                "/api/local-shutdown",
                headers={"Origin": origin},
                json={"confirmation": "close-local-app"},
            ).status_code
            == 404
        )
    assert not callbacks


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_confirmed_local_close_really_stops_the_owned_runtime_without_saving_a_draft(
    tmp_path: Path,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    archive = gallery_fixture(tmp_path)
    with archive.connection() as db:
        rows = db.execute("SELECT id FROM metadata ORDER BY id").fetchall()
    settings = tmp_path / "settings.json"
    shots = Path("artifacts/foundation/local-close/captures")
    shots.mkdir(parents=True, exist_ok=True)
    entered, canceled = threading.Event(), threading.Event()
    with (
        owned(tmp_path, capture=(entered, canceled)) as (url, headers, server),
        sync_playwright() as play,
        httpx.Client(base_url=url, timeout=4.0, trust_env=False) as request,
    ):
        command = {"confirmation": "close-local-app"}
        endpoint = "/api/local-shutdown"
        assert request.put(endpoint, headers={"Origin": url}, json=command).status_code == 401
        assert (
            request.put(
                endpoint,
                headers={**headers, "Origin": "https://untrusted.invalid"},
                json=command,
            ).status_code
            == 403
        )
        assert (
            request.put(
                endpoint,
                headers={**headers, "Origin": url},
                json={"confirmation": True},
            ).status_code
            == 422
        )
        assert server.is_alive()
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Settings", exact=True).click()
        setting = page.get_by_role("combobox", name="Theme", exact=True)
        expect(setting).to_be_enabled()
        selected = "light" if theme == "dark" else "dark"
        setting.select_option(selected)
        page.get_by_role("button", name="Save settings").click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        original = settings.read_bytes()
        setting.select_option(theme)
        close = page.get_by_role("button", name="Close local app")
        close.click()
        dialog = page.get_by_role("dialog", name="Close Civitai Discovery")
        expect(
            dialog.get_by_text("Unsaved settings changes will not be saved.", exact=False)
        ).to_be_visible()
        expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
        page.screenshot(path=shots / f"confirm-{width}.png")
        dialog.get_by_role("button", name="Cancel").click()
        expect(close).to_be_focused()
        expect(setting).to_have_value(theme)
        assert server.is_alive() and settings.read_bytes() == original
        started = page.request.put(
            url + "/api/data",
            headers={"Origin": url},
            data={"action": "refresh"},
        )
        assert started.ok and entered.wait(5)
        close.click()
        with page.expect_response(lambda response: response.url.endswith(endpoint)) as receipt:
            dialog.get_by_role("button", name="Close app", exact=True).click()
        assert receipt.value.json() == {"closing": True}
        expect(page.get_by_text("Discovery is closing.", exact=False)).to_be_visible()
        server.join(10)
        assert not server.is_alive() and canceled.is_set() and settings.read_bytes() == original
        assert not errors
        browser.close()
    with owned(tmp_path) as (url, headers, server):
        with httpx.Client(base_url=url, timeout=4.0, trust_env=False) as review:
            assert (
                review.get("/api/settings", headers=headers).json()["values"]["theme"] == selected
            )
        assert server.is_alive() and settings.read_bytes() == original
    with archive.connection() as db:
        assert db.execute("SELECT id FROM metadata ORDER BY id").fetchall() == rows
        integrity = db.execute("PRAGMA integrity_check").fetchone()
        assert integrity is not None and integrity[0] == "ok"
