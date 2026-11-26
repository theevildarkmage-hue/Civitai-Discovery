"""Test the real HTTPS listener with an ephemeral, synthetic certificate."""

import ipaddress
import socket
import ssl
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from discovery_core.main import LocalServices, create_app
from discovery_core.network import NetworkPolicy
from fastapi import Request
from playwright.sync_api import expect, sync_playwright


def self_signed(root: Path) -> tuple[Path, Path]:
    private = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    identity = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Discovery loopback fixture")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(identity)
        .issuer_name(identity)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(private, hashes.SHA256())
    )
    cert = root / "loopback-cert.pem"
    key = root / "loopback-key.pem"
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert, key


def test_authenticated_https_browser_and_unauthorized_peer(tmp_path: Path) -> None:
    cert, key = self_signed(tmp_path)

    def fixture_auth(request: Request) -> bool:
        return request.headers.get("x-test-session") == "synthetic-browser"

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        url = f"https://127.0.0.1:{port}"
        network = NetworkPolicy.remote(url, port=port, tls=True)
        services = replace(LocalServices.from_root(tmp_path, network), authorize=fixture_auth)
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(services),
                log_level="warning",
                proxy_headers=False,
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
                page.get_by_role("navigation").get_by_role("button", name="Settings").click()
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
