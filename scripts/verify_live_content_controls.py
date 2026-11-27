"""Manual, read-only D11 verification. No workspace session or hosted enrollment."""

import argparse
import json
import secrets
import socket
import time
from collections.abc import Callable
from html import escape
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from discovery_core.content_mirror import ContentMirror
from discovery_core.identity_http import LEGACY_CALLBACK, LEGACY_CLIENT_ID
from discovery_core.identity_transport import Civitai, Transport
from discovery_core.social_gateway import SocialError, SocialGateway

ORIGIN = "http://localhost:8765"
PROMPT = b"""<!doctype html><meta charset=utf-8><title>Discovery read-only verification</title>
<h1>Verify Civitai content controls</h1><p>Use a disposable Civitai test account.
This reads the existing controls once, makes no changes, and does not enroll the account.
The local result contains no private account data.</p>
<form method=post action=/authorize><button>Continue to Civitai read-only consent</button></form>"""


def authorization(provider: Civitai, state: str, verifier: str) -> str:
    original = urlsplit(provider.authorization_url(state, verifier, secrets.token_urlsafe(32)))
    fields = parse_qs(original.query)
    fields["scope"] = ["openid UserRead"]
    return urlunsplit(original._replace(query=urlencode(fields, doseq=True)))


def run_read(provider: Civitai, code: str, verifier: str) -> dict[str, bool]:
    grant, _ = provider.redeem(code, verifier)
    if grant.user_write or grant.social_write or grant.collections_read or grant.collections_write:
        raise ValueError("A grant with additional privileges was not used.")
    owner, _name = provider.profile(grant)

    def allowed() -> bool:
        return time.time() < grant.expires_at

    wire = SocialGateway(lambda: (owner, grant.access) if allowed() else None)
    with TemporaryDirectory(prefix="discovery-provider-check-") as temporary:
        mirror = ContentMirror(Path(temporary), wire)
        mirror.import_snapshot(
            owner,
            allowed,
            lambda: wire.content_controls(owner, Event(), time.monotonic() + 35, allowed),
        )
        before = mirror.status(owner)
        if before["importState"] != "current" or before["counts"] is None:
            raise ValueError("The imported mirror was not current.")

        def withheld() -> object:
            raise SocialError("controlled-read-unavailable")

        try:
            mirror.import_snapshot(owner, allowed, withheld)
        except SocialError:
            pass
        else:
            raise ValueError("The failure probe did not fail.")
        after = mirror.status(owner)
        if after["generation"] != before["generation"] or after["counts"] != before["counts"]:
            raise ValueError("The failed refresh replaced the verified mirror.")
    return {"liveRead": True, "normalizedCurrentMirror": True, "retainedAfterInjectedFailure": True}


def serve_consent(
    wait_seconds: int, on_callback: Callable[[str, str], dict[str, bool]], provider: Civitai
) -> dict[str, bool] | None:
    state, verifier, cookie = (secrets.token_urlsafe(32) for _ in range(3))
    consumed = False
    begun = False
    results: list[dict[str, bool]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            pass  # The redirect query may contain a short-lived authorization code.

        def _reply(
            self, status: int, body: bytes = b"", *, referrer: str = "no-referrer", **headers: str
        ) -> None:
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", referrer)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; form-action 'self'; frame-ancestors 'none'",
            )
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_POST(self) -> None:
            nonlocal begun
            if (
                self.headers.get_all("Host") != ["localhost:8765"]
                or self.headers.get_all("Origin") != [ORIGIN]
                or self.path != "/authorize"
                or begun
            ):
                self._reply(403)
                return
            begun = True
            # A link starts a normal navigation. Chromium can otherwise apply
            # form-action 'self' to the redirected cross-site form submission.
            target = escape(authorization(provider, state, verifier), quote=True)
            onward = (
                '<!doctype html><meta charset="utf-8"><title>Continue to Civitai</title>'
                "<h1>Authorize read-only access</h1>"
                f'<a href="{target}" rel="noreferrer">Open Civitai authorization</a>'
            )
            self._reply(
                200,
                onward.encode(),
                Set_Cookie=f"verification={cookie}; Path=/oauth/callback; HttpOnly; SameSite=Lax; Max-Age={wait_seconds}",
            )

        def do_GET(self) -> None:
            nonlocal consumed
            if self.headers.get_all("Host") != ["localhost:8765"]:
                self._reply(403)
                return
            if self.path == "/":
                # Keep the Origin of the same-origin form POST available to
                # its CSRF check, while suppressing cross-site referrers.
                self._reply(200, PROMPT, referrer="same-origin")
                return
            target = urlsplit(self.path)
            if (
                target.path != "/oauth/callback"
                or consumed
                or not begun
                or len(target.query) > 4096
            ):
                self._reply(404)
                return
            try:
                supplied = SimpleCookie()
                supplied.load(self.headers.get("Cookie", ""))
                flow = supplied.get("verification")
                fields = parse_qs(target.query, max_num_fields=12)
            except ValueError, CookieError:
                self._reply(422)
                return
            callback_state, code = fields.get("state", []), fields.get("code", [])
            if (
                flow is None
                or not secrets.compare_digest(flow.value, cookie)
                or len(callback_state) != 1
                or not secrets.compare_digest(callback_state[0], state)
            ):
                self._reply(403)
                return
            consumed = True
            headers = {
                "Set_Cookie": "verification=; Path=/oauth/callback; HttpOnly; SameSite=Lax; Max-Age=0"
            }
            try:
                if len(code) != 1 or "error" in fields:
                    raise ValueError("Consent was not completed.")
                results.append(on_callback(code[0], verifier))
            except OSError, ValueError, RuntimeError:
                self._reply(
                    503,
                    b"The read-only check did not complete. No account data was printed.",
                    **headers,
                )
                return
            self._reply(200, b"The read-only check passed. You can close this tab.", **headers)

    class BoundedConsent(HTTPServer):
        def get_request(self) -> tuple[socket.socket, tuple[str, int]]:
            request, peer = super().get_request()
            request.settimeout(4)
            return request, peer

        def handle_error(self, _request: object, _client_address: object) -> None:
            pass  # Do not print callback URLs, request headers or raw provider errors.

    with BoundedConsent(("127.0.0.1", 8765), Handler) as server:
        server.timeout = 0.5
        print(
            f"Open {ORIGIN}/ and approve read-only access in a disposable Civitai account.",
            flush=True,
        )
        limit = time.monotonic() + wait_seconds
        while not consumed and time.monotonic() < limit:
            server.handle_request()
    return results[0] if results else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wait-seconds", type=int, default=240, choices=range(30, 601), metavar="30–600"
    )
    options = parser.parse_args()
    provider = Civitai(LEGACY_CLIENT_ID, LEGACY_CALLBACK, Transport())
    try:
        receipt = serve_consent(
            options.wait_seconds,
            lambda code, verifier: run_read(provider, code, verifier),
            provider,
        )
    except OSError:
        print("The registered local callback could not be opened.")
        return 1
    if receipt is None:
        print("No live verification was completed.")
        return 1
    print(json.dumps(receipt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
