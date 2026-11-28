"""Synthetic provider and Edge for contract tests. All actual upstream I/O is intercepted."""

import base64
import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from discovery_core.identity import Identity
from discovery_core.identity_transport import (
    AUTH,
    SCOPE,
    Civitai,
    DiscoveryEdge,
    Transport,
    b64,
    digest,
)
from discovery_core.vault import Vault

EDGE = "https://synthetic-project.supabase.co/functions/v1/community-v1"
CLIENT = "fixture-discovery-client"
MEMBER = 2718
ACCESS = "synthetic-civitai-access"
REFRESH = "synthetic-civitai-refresh"


def decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * ((-len(text)) % 4))


def signature(key: ec.EllipticCurvePrivateKey, message: bytes) -> str:
    r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    return b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def verify(key: ec.EllipticCurvePublicKey, message: bytes, proof: str) -> None:
    data = decode(proof)
    assert len(data) == 64
    der = utils.encode_dss_signature(
        int.from_bytes(data[:32], "big"), int.from_bytes(data[32:], "big")
    )
    key.verify(der, message, ec.ECDSA(hashes.SHA256()))


@dataclass
class ProviderFixture:
    clock: int = field(default_factory=lambda: int(time.time()))
    member: int = MEMBER
    cloud_down: bool = False
    civitai_down: bool = False
    denied: bool = False
    refreshes: int = 0
    issue_refresh: bool = True
    initial_scope: int | str | list[str] | None = None
    refreshed_scope: int | str | list[str] | None = None
    profile_reads: int = 0
    challenge_calls: int = 0
    logout_calls: int = 0
    revoked_tokens: list[str] = field(default_factory=list)
    rotated_pair: tuple[str, str] | None = None
    code_redeems: int = 0
    rotation_receipts: list[tuple[str, str]] = field(default_factory=list)
    enrolled: set[int] = field(default_factory=set)
    challenges: dict[str, tuple[str, ec.EllipticCurvePublicKey]] = field(default_factory=dict)
    codes: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    used_assertions: set[str] = field(default_factory=set)
    edge_operations: list[str] = field(default_factory=list)
    signing_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )
    device_key: ec.EllipticCurvePublicKey | None = None
    request_lock: threading.Lock = field(default_factory=threading.Lock)

    def build(self, root: Path, callback: str) -> Identity:
        transport = Transport(httpx.MockTransport(self.handle))
        return Identity(
            Civitai(CLIENT, callback, transport),
            DiscoveryEdge(EDGE, CLIENT, transport),
            Vault(root / "identity.vault", b"\x73" * 32),
            lambda: self.clock,
        )

    def issue_code(self, authorization: str) -> tuple[str, str]:
        assert authorization.startswith(AUTH + "/authorize?")
        query = parse_qs(urlsplit(authorization).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["client_id"] == [CLIENT]
        assert query["scope"] == [f"openid offline_access {SCOPE}"]
        code = secrets.token_urlsafe(32)
        self.codes[code] = (
            query["nonce"][0],
            query["code_challenge"][0],
            query["redirect_uri"][0],
        )
        return query["state"][0], code

    def synthetic_assertion(self, nonce: str) -> str:
        header = b64(b'{"alg":"ES256","kid":"fixture"}')
        body = b64(json.dumps({"sub": str(self.member), "aud": CLIENT, "nonce": nonce}).encode())
        message = f"{header}.{body}"
        return f"{message}.{signature(self.signing_key, message.encode())}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.request_lock:
            url = str(request.url)
            if url.startswith(AUTH + "/"):
                return self.provider(request)
            assert url == EDGE, "Synthetic test attempted an unexpected destination"
            return self.edge(request)

    def provider(self, request: httpx.Request) -> httpx.Response:
        if self.civitai_down:
            return httpx.Response(503)
        if request.url.path.endswith("/userinfo"):
            accepted_access = (
                self.rotated_pair[0] if self.rotated_pair and self.refreshes else ACCESS
            )
            assert request.headers["authorization"] == f"Bearer {accepted_access}"
            self.profile_reads += 1
            return httpx.Response(
                200, json={"id": str(self.member), "username": "SyntheticCreator"}
            )
        form = parse_qs(request.content.decode())
        assert form["client_id"] == [CLIENT]
        if request.url.path.endswith("/revoke"):
            self.logout_calls += 1
            self.revoked_tokens.extend(form["token"])
            return httpx.Response(204)
        if form["grant_type"] == ["refresh_token"]:
            accepted_refresh = (
                self.rotated_pair[1] if self.rotated_pair and self.refreshes else REFRESH
            )
            assert form["refresh_token"] == [accepted_refresh]
            self.refreshes += 1
            return httpx.Response(
                200,
                json={
                    "access_token": self.rotated_pair[0] if self.rotated_pair else ACCESS,
                    "refresh_token": self.rotated_pair[1] if self.rotated_pair else REFRESH,
                    **({"expires_in": 7200} if self.rotated_pair else {}),
                    **({"scope": self.refreshed_scope} if self.refreshed_scope is not None else {}),
                },
            )
        assert form["grant_type"] == ["authorization_code"]
        nonce, pkce, callback = self.codes.pop(form["code"][0])
        assert form["redirect_uri"] == [callback]
        assert b64(hashlib.sha256(form["code_verifier"][0].encode()).digest()) == pkce
        self.code_redeems += 1
        return httpx.Response(
            200,
            json={
                "access_token": ACCESS,
                **({"refresh_token": REFRESH} if self.issue_refresh else {}),
                **({"scope": self.initial_scope} if self.initial_scope is not None else {}),
                "id_token": self.synthetic_assertion(nonce),
            },
        )

    def edge(self, request: httpx.Request) -> httpx.Response:
        raw = request.content.decode()
        assert ACCESS not in raw and REFRESH not in raw
        assert "origin" not in request.headers
        operation = json.loads(raw)
        name = operation["operation"]
        self.edge_operations.append(name)
        if name == "identityRenew":
            assert self.device_key is not None
            request_id, nonce, issued = (
                operation["requestId"],
                operation["attemptNonce"],
                operation["issuedAt"],
            )
            credential = "sdr_" + "r" * 43
            assert operation["credential"] == credential
            message = f"discovery-renew-v1\n{digest(credential)}\n{request_id}\n{nonce}\n{issued}"
            verify(self.device_key, message.encode(), operation["signature"])
            self.rotation_receipts.append((request_id, nonce))
        if self.cloud_down:
            return httpx.Response(503)
        if self.denied:
            return httpx.Response(403)
        if operation["apiVersion"] == 2:
            assert "authorization" not in request.headers
        if name == "identityChallenge":
            self.challenge_calls += 1
            public = operation["devicePublicKey"]
            x, y = (int.from_bytes(decode(public[axis]), "big") for axis in ("x", "y"))
            key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
            challenge, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.challenges[challenge] = (nonce, key)
            return httpx.Response(
                200,
                json={
                    "apiVersion": 2,
                    "audience": CLIENT,
                    "devicePublicKey": public,
                    "challenge": challenge,
                    "nonce": nonce,
                    "expiresAt": int(time.time()) + 300,
                },
            )
        if name == "identityExchange":
            proof = operation["identityAssertion"]
            challenge = operation["challenge"]
            header, body, sig = proof.split(".")
            claims = json.loads(decode(body))
            nonce, device = self.challenges[challenge]
            if claims["nonce"] != nonce or claims["aud"] != CLIENT or proof in self.used_assertions:
                return httpx.Response(401)
            try:
                verify(self.signing_key.public_key(), f"{header}.{body}".encode(), sig)
                verify(
                    device,
                    f"discovery-enroll-v1\n{challenge}\n{digest(proof)}".encode(),
                    operation["deviceSignature"],
                )
            except InvalidSignature:
                return httpx.Response(401)
            self.used_assertions.add(proof)
            self.enrolled.add(int(claims["sub"]))
            self.device_key = device
            return self.cloud_grant(int(claims["sub"]))
        if name == "identityRenew":
            return self.cloud_grant(self.member)
        assert request.headers["authorization"] == "Bearer sdc_" + "s" * 43
        if name == "identityLogout":
            self.logout_calls += 1
            return httpx.Response(204)
        assert name == "status"
        return httpx.Response(200, json={"apiVersion": 1, "member": {"id": self.member}})

    @staticmethod
    def cloud_grant(member: int) -> httpx.Response:
        now = int(time.time())
        return httpx.Response(
            200,
            json={
                "apiVersion": 2,
                "session": "sdc_" + "s" * 43,
                "expiresAt": now + 43200,
                "member": {"id": member},
                "renewal": {
                    "credential": "sdr_" + "r" * 43,
                    "expiresAt": now + 86400,
                    "absoluteExpiresAt": now + 60 * 86400,
                },
            },
        )


def authorize(identity: Identity, fixture: ProviderFixture) -> str:
    url, flow = identity.begin()
    state, code = fixture.issue_code(url)
    return identity.complete(flow, state, code)
