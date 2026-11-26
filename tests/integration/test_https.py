"""Test the real HTTPS listener with an ephemeral, synthetic certificate."""

import socket
import ssl
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import httpx
import uvicorn
from conftest import bind_browser_port
from discovery_core.main import LocalServices, create_app
from discovery_core.network import NetworkPolicy
from fastapi import Request
from playwright.sync_api import expect, sync_playwright
from tls_harness import self_signed


def test_authenticated_https_browser_and_unauthorized_peer(tmp_path: Path) -> None:
    cert, key = self_signed(tmp_path)

    def fixture_auth(request: Request) -> bool:
        return request.headers.get("x-test-session") == "synthetic-browser"

    with socket.socket() as sock:
        port = bind_browser_port(sock)
        url = f"https://127.0.0.1:{port}"
        network = NetworkPolicy.remote(url, port=port, tls=True)
        services = replace(LocalServices.from_root(tmp_path, network), authorize=fixture_auth)
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(services),
                log_level="warning",
                proxy_headers=False,
                loop="conftest:windows_browser_event_loop" if sys.platform == "win32" else "auto",
                ssl_certfile=cert,
                ssl_keyfile=key,
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            trust = ssl.create_default_context(cafile=str(cert))
            with httpx.Client(base_url=url, verify=trust, trust_env=False) as client:
                assert client.get("/api/settings").status_code == 401
                assert (
                    client.get("/healthz", headers={"Host": "unrelated.invalid"}).status_code == 403
                )
                assert client.get("/healthz").json() == {"status": "ok"}
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                # Only the disposable browser permits this explicitly synthetic certificate.
                page = browser.new_page(
                    ignore_https_errors=True,
                    extra_http_headers={"x-test-session": "synthetic-browser"},
                )
                page.goto(url)
                page.get_by_role("button", name="Account menu").click()
                page.get_by_role("button", name="Settings", exact=True).click()
                expect(page.get_by_label("Local port")).to_have_value("8907")
                page.get_by_label("Theme").select_option("dark")
                page.get_by_role("button", name="Save settings").click()
                expect(page.get_by_text("Settings saved.")).to_be_visible()
                assert services.settings.read().core.theme == "dark"
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
