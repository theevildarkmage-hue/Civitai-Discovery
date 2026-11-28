"""Browser wire boundary. Provider credentials never enter responses or cookies."""

import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .identity import FLOW_TTL, SESSION_TTL, WITHDRAWAL_TTL, Identity, SessionState
from .identity_transport import (
    Civitai,
    DiscoveryEdge,
    IdentityDenied,
    IdentityUnavailable,
    Transport,
)
from .network import NetworkPolicy
from .vault import Vault, VaultError

CALLBACK_PATH = "/oauth/callback"
LEGACY_CALLBACK = "http://localhost:8765/oauth/callback"
# The stable v3 public registration, not an OAuth secret or issuer signing key.
LEGACY_CLIENT_ID = "b9e2edf5-4bf0-4381-8823-ed01603256c5"
LOCAL_SESSION = "discovery-session"
LOCAL_FLOW = "discovery-flow"
LOGOUT_PATH = "/api/auth/logout"


def make_identity(
    root: Path,
    key_file: Path,
    client_id: str,
    redirect_uri: str,
    endpoint: str,
    network: NetworkPolicy,
) -> Identity:
    if redirect_uri not in {
        *(origin + CALLBACK_PATH for origin in network.origins),
        *([LEGACY_CALLBACK] if network.mode == "loopback" else []),
    }:
        raise ValueError(
            "OAuth callback must use the exact registered server origin and /oauth/callback."
        )
    transport = Transport()
    return Identity(
        Civitai(client_id, redirect_uri, transport),
        DiscoveryEdge(endpoint, client_id, transport),
        Vault.from_key_file(root, key_file),
    )


def make_offline_enrollment_preview(root: Path, network: NetworkPolicy) -> Identity:
    """Use real Civitai OAuth with hosted enrollment deliberately disconnected."""
    vault_file = root / "identity.vault"
    if network.mode != "loopback" or vault_file.exists() or vault_file.is_symlink():
        raise ValueError(
            "The offline enrollment preview needs isolated loopback data without an identity vault."
        )
    return Identity(
        Civitai(LEGACY_CLIENT_ID, LEGACY_CALLBACK, Transport()),
        None,
        Vault(vault_file, secrets.token_bytes(32)),
    )


class BrowserIdentity:
    def __init__(self, identity: Identity, *, secure: bool, app_origin: str = "") -> None:
        self.identity = identity
        self.secure = secure
        self.app_origin = app_origin
        self.session_name = "__Host-" + LOCAL_SESSION if secure else LOCAL_SESSION
        self.flow_name = "__Secure-" + LOCAL_FLOW if secure else LOCAL_FLOW
        self.withdrawal_name = ("__Secure-" if secure else "") + "discovery-withdrawal"

    def state(self, request: Request) -> SessionState:
        return self.identity.status(request.cookies.get(self.session_name))

    def register(self, app: FastAPI, *, callback: bool = True) -> None:
        app.post("/api/auth/start")(self.start)
        app.post(LOGOUT_PATH)(self.logout)
        if callback:
            app.get(CALLBACK_PATH)(self.callback)

    def start(self, request: Request) -> Response:
        redirect_uri = self.identity.provider.redirect_uri
        expected_origin = redirect_uri.removesuffix(CALLBACK_PATH)
        origin = request.headers.get("origin")
        if redirect_uri == LEGACY_CALLBACK:
            valid = origin == self.app_origin
        else:
            valid = origin == expected_origin
        if not valid:
            return JSONResponse(
                {"detail": "Open the configured Discovery address before signing in."},
                status_code=409,
            )
        try:
            url, browser = self.identity.begin(request.cookies.get(self.session_name))
        except IdentityDenied:
            return JSONResponse(
                {"detail": "Sign-in is in progress or was denied."}, status_code=409
            )
        except IdentityUnavailable, VaultError:
            return JSONResponse(
                {"detail": "Verified sign-in is temporarily unavailable."}, status_code=503
            )
        response = JSONResponse({"location": url})
        response.set_cookie(
            self.flow_name,
            browser,
            max_age=FLOW_TTL,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path=CALLBACK_PATH,
        )
        return response

    def callback(self, request: Request) -> Response:
        landing = self.app_origin + "/"
        query = request.query_params
        if any(len(query.getlist(field)) > 1 for field in ("code", "state", "error")):
            return RedirectResponse(landing + "?signin=failed", status_code=303)
        withdrawal = secrets.token_urlsafe(32)
        try:
            session = self.identity.complete(
                request.cookies.get(self.flow_name),
                query.get("state", ""),
                query.get("code"),
                canceled="error" in query,
                withdrawal=withdrawal,
            )
        except IdentityDenied, IdentityUnavailable, VaultError:
            return RedirectResponse(landing + "?signin=failed", status_code=303)
        response = RedirectResponse(landing, status_code=303)
        response.set_cookie(
            self.session_name,
            session,
            max_age=SESSION_TTL,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            self.withdrawal_name,
            withdrawal,
            max_age=WITHDRAWAL_TTL,
            httponly=True,
            secure=self.secure,
            samesite="strict",
            path=LOGOUT_PATH,
        )
        response.delete_cookie(
            self.flow_name, path=CALLBACK_PATH, httponly=True, secure=self.secure
        )
        return response

    def logout(self, request: Request, background: BackgroundTasks) -> Response:
        try:
            result = self.identity.logout(
                request.cookies.get(self.session_name), request.cookies.get(self.withdrawal_name)
            )
        except VaultError:
            return JSONResponse(
                {"detail": "The protected local grant could not be removed."}, status_code=503
            )
        if result.outcome == "withdrawn":
            background.add_task(self.identity.revoke, result.grants)
        response = JSONResponse(
            {"outcome": result.outcome},
            status_code=409 if result.outcome == "no-matching-session" else 200,
            background=background,
        )
        response.delete_cookie(self.session_name, path="/", httponly=True, secure=self.secure)
        response.delete_cookie(
            self.withdrawal_name,
            path=LOGOUT_PATH,
            httponly=True,
            secure=self.secure,
            samesite="strict",
        )
        response.delete_cookie(
            self.flow_name, path=CALLBACK_PATH, httponly=True, secure=self.secure
        )
        return response


@contextmanager
def legacy_callback_listener(browser: BrowserIdentity | None) -> Iterator[None]:
    if browser is None or browser.identity.provider.redirect_uri != LEGACY_CALLBACK:
        yield
        return
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get(CALLBACK_PATH)
    def callback(request: Request) -> Response:
        if request.headers.getlist("host") != ["localhost:8765"]:
            return Response(status_code=403)
        response = browser.callback(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 8765))
        except OSError:
            raise RuntimeError(
                "Port 8765 is already in use. Close the process using it before signing in."
            ) from None
        server = uvicorn.Server(
            uvicorn.Config(
                app, access_log=False, log_level="warning", proxy_headers=False, server_header=False
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline and thread.is_alive():
                time.sleep(0.02)
            if not server.started:
                raise RuntimeError("The local OAuth callback could not start.")
            yield
        finally:
            server.should_exit = True
            thread.join(timeout=5)
