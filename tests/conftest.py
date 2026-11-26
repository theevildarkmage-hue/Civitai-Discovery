"""Serve real production assembly on a process-owned socket for tests."""

import secrets
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import uvicorn
from discovery_core.main import LocalServices, create_app
from discovery_core.network import NetworkPolicy
from fastapi import Request


@dataclass(frozen=True)
class Harness:
    url: str
    services: LocalServices
    headers: dict[str, str]


def serve(root: Path, *, fixtures: bool) -> Iterator[Harness]:
    ticket = secrets.token_urlsafe(32)

    def authorized(request: Request) -> bool:
        return secrets.compare_digest(request.headers.get("x-test-session", ""), ticket)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        services = LocalServices.from_root(root, NetworkPolicy.loopback(port))
        if fixtures:
            services = replace(services, authorize=authorized)
        services.recovery.begin()
        services.diagnostics.append("startup")
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(services), log_level="warning", proxy_headers=False, lifespan="off"
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started, "Owned loopback server not ready"
            yield Harness(f"http://127.0.0.1:{port}", services, {"x-test-session": ticket})
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive(), "Owned loopback server failed to stop"
            services.recovery.finish()


@pytest.fixture(scope="session")
def app_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    for app in serve(tmp_path_factory.mktemp("foundation"), fixtures=False):
        yield app.url


@pytest.fixture
def local_app(tmp_path: Path) -> Iterator[Harness]:
    yield from serve(tmp_path, fixtures=True)
