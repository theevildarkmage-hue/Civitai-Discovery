"""Serve real production assembly on a process-owned socket for tests."""

import asyncio
import secrets
import shutil
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import uvicorn
from discovery_core.account_avatar import AccountAvatar
from discovery_core.app_packages import PackageManager
from discovery_core.content_mirror import ContentMirror
from discovery_core.data_http import DataServices
from discovery_core.identity import SessionState
from discovery_core.identity_http import BrowserIdentity
from discovery_core.legacy_cache import LegacyCacheTransfer
from discovery_core.legacy_preferences import LegacyPreferenceTransfer
from discovery_core.legacy_seen import LegacySeenTransfer
from discovery_core.main import WEB, LocalServices, create_app
from discovery_core.module_media import MediaRelay
from discovery_core.modules import ModuleRegistry
from discovery_core.network import NetworkPolicy
from discovery_core.snapshots import RecoverySnapshots
from fastapi import Request
from tls_harness import self_signed


@dataclass(frozen=True)
class Harness:
    url: str
    services: LocalServices
    headers: dict[str, str]


def windows_browser_event_loop() -> asyncio.AbstractEventLoop:
    # Chromium's canceled routed requests can reset sockets during Proactor teardown.
    return asyncio.SelectorEventLoop()


def bind_browser_port(sock: socket.socket) -> int:
    # Port zero can allocate browser-blocked service ports on the Windows runners.
    for _ in range(64):
        port = 49152 + secrets.randbelow(16384)
        try:
            sock.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
    raise RuntimeError("No available high loopback port for the browser harness.")


def serve(
    root: Path,
    *,
    fixtures: bool,
    fixture_owner: int | Callable[[], int] | None = None,
    fixture_social: bool = False,
    fixture_collection_grants: Callable[[], tuple[bool, bool]] | None = None,
    fixture_user_grant: Callable[[], bool] | None = None,
    tls: bool = False,
    tls_hostname: str = "127.0.0.1",
    identity_factory: Callable[[str], BrowserIdentity] | None = None,
    data: DataServices | None = None,
    archive_recovery: RecoverySnapshots | None = None,
    content: ContentMirror | None = None,
    module_factory: Callable[[LocalServices], ModuleRegistry] | None = None,
    media: MediaRelay | None = None,
    package_factory: Callable[[ModuleRegistry], PackageManager] | None = None,
    snapshot_web: bool = False,
    account_avatar: AccountAvatar | None = None,
    legacy_viewing: LegacySeenTransfer | None = None,
    legacy_preferences: LegacyPreferenceTransfer | None = None,
    legacy_caches: LegacyCacheTransfer | None = None,
) -> Iterator[Harness]:
    ticket = secrets.token_urlsafe(32)

    def authorized(request: Request) -> bool | SessionState:
        approved = secrets.compare_digest(request.headers.get("x-test-session", ""), ticket)
        if approved and fixture_owner is not None:
            owner = fixture_owner() if callable(fixture_owner) else fixture_owner
            reads, writes = (
                fixture_collection_grants() if fixture_collection_grants else (False, False)
            )
            return SessionState(
                True,
                "online",
                owner_id=owner,
                social_write=fixture_social,
                collections_read=reads,
                collections_write=writes,
                user_write=bool(fixture_user_grant and fixture_user_grant()),
            )
        return approved

    with socket.socket() as sock:
        port = bind_browser_port(sock)
        url = f"https://{tls_hostname}:{port}" if tls else f"http://127.0.0.1:{port}"
        cert, key = self_signed(root) if tls else (None, None)
        network = (
            NetworkPolicy.remote(url, port=port, tls=True) if tls else NetworkPolicy.loopback(port)
        )
        services = LocalServices.from_root(root, network)
        if fixtures:
            services = replace(services, authorize=authorized)
        if identity_factory:
            services = replace(services, identity=identity_factory(url + "/oauth/callback"))
        if data is not None:
            services = replace(services, data=data)
        if archive_recovery is not None:
            services = replace(services, archive_recovery=archive_recovery)
        if content is not None:
            services = replace(services, content=content)
        if account_avatar is not None:
            services = replace(services, account_avatar=account_avatar)
        if legacy_viewing is not None:
            services = replace(services, legacy_viewing=legacy_viewing)
        if legacy_preferences is not None or legacy_caches is not None:
            services = replace(
                services, legacy_preferences=legacy_preferences, legacy_caches=legacy_caches
            )
        if module_factory is not None:
            services = replace(services, modules=module_factory(services), media=media)
        if package_factory is not None and services.modules is not None:
            services = replace(services, packages=package_factory(services.modules))
        services.recovery.begin()
        services.diagnostics.append("startup")
        # The interactive acceptance demo can remain open across subsequent developer builds.
        web = shutil.copytree(WEB, root / "built-shell") if snapshot_web else WEB
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(services, web),
                log_level="warning",
                proxy_headers=False,
                lifespan="off",
                timeout_keep_alive=5,
                timeout_graceful_shutdown=5,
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
            assert server.started, "Owned loopback server not ready"
            with data.running() if data is not None else nullcontext():
                yield Harness(url, services, {"x-test-session": ticket})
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
