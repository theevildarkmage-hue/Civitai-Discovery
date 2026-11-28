"""Bounded Civitai OAuth and Discovery Edge contracts, with disjoint credentials."""

import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .identity_models import CivitaiGrant, CloudGrant, Renewal

AUTH = "https://auth.civitai.com/api/auth/oauth"
USER_WRITE = 1 << 1
COLLECTIONS_READ = 1 << 17
COLLECTIONS_WRITE = 1 << 18
SOCIAL_WRITE = 1 << 19
SCOPE = 1 | 32 | USER_WRITE | COLLECTIONS_READ | COLLECTIONS_WRITE | SOCIAL_WRITE
RANDOM_ID = re.compile(r"[A-Za-z0-9_-]{43}")
SESSION = re.compile(r"sdc_[A-Za-z0-9_-]{43}")
RENEWAL = re.compile(r"sdr_[A-Za-z0-9_-]{43}")
ASSERTION = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
EDGE_ENDPOINT = re.compile(r"https://[a-z0-9-]+\.supabase\.co/functions/v1/community-v1")
BODY_LIMIT = 65536


class IdentityUnavailable(RuntimeError):
    pass


class IdentityDenied(RuntimeError):
    pass


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def token(value: object, grammar: re.Pattern[str] | None = None) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 8192
        or re.fullmatch(r"[\x21-\x7e]+", value) is None
        or (grammar is not None and grammar.fullmatch(value) is None)
    ):
        raise IdentityDenied("Authorization did not contain the expected credential.")
    return value


def numeric_id(value: object) -> int:
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[1-9]\d{0,15}", value, re.ASCII):
        result = int(value)
    else:
        raise IdentityDenied("The account identity could not be verified.")
    if not 0 < result <= 9_007_199_254_740_991:
        raise IdentityDenied("The account identity could not be verified.")
    return result


def expiry(value: object, now: int, maximum: int) -> int:
    if type(value) is not int or not now < value <= now + maximum:
        raise IdentityDenied("Authorization did not contain a valid expiry.")
    return value


class Transport:
    def __init__(self, engine: httpx.BaseTransport | None = None) -> None:
        self.engine = engine

    def exchange(
        self,
        method: str,
        url: str,
        *,
        form: dict[str, str] | None = None,
        body: dict[str, object] | None = None,
        bearer: str | None = None,
        allow_empty: bool = False,
        application_errors: bool = False,
        identity_edge: bool = False,
        timeout: float = 8.0,
    ) -> dict[str, object]:
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "CivitaiDiscovery/4.0",
        }
        if bearer is not None:
            headers["Authorization"] = f"Bearer {token(bearer)}"
        deadline = time.monotonic() + min(12, timeout * 2)
        try:
            with (
                httpx.Client(
                    transport=self.engine, timeout=timeout, trust_env=False, follow_redirects=False
                ) as client,
                client.stream(
                    method,
                    url,
                    data=form,
                    json=body,
                    headers=headers,
                ) as response,
            ):
                status = response.status_code
                if status >= 500 or status == 408 or status == 429 and not application_errors:
                    raise IdentityUnavailable("The identity service is temporarily unavailable.")
                if status in (401, 403) and not application_errors:
                    raise IdentityDenied("The identity service denied authorization.")
                if 200 <= status < 300 and allow_empty:
                    return {}
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise IdentityUnavailable("The identity response encoding was unexpected.")
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=4096):
                    if time.monotonic() > deadline:
                        raise IdentityUnavailable("The identity response exceeded its time limit.")
                    if len(data) + len(chunk) > BODY_LIMIT:
                        raise IdentityUnavailable("The identity response exceeded its limit.")
                    data.extend(chunk)
                try:
                    payload = json.loads(data)
                except ValueError, RecursionError:
                    if application_errors and status in (401, 403, 429):
                        return {"apiVersion": 1, "httpStatus": status}
                    raise IdentityUnavailable("The identity response could not be read.") from None
                if not isinstance(payload, dict):
                    if application_errors and status in (401, 403, 429):
                        return {"apiVersion": 1, "httpStatus": status}
                    raise IdentityUnavailable("The identity response could not be read.")
                if status == 400 and payload.get("error") in ("invalid_grant", "invalid_client"):
                    raise IdentityDenied("The identity grant is no longer valid.")
                if (
                    identity_edge
                    and status in (400, 409, 422)
                    and payload.get("apiVersion") in (1, 2)
                    and payload.get("code") in ("AUTH_REQUIRED", "AUTH_EXPIRED", "FORBIDDEN")
                ):
                    raise IdentityDenied("Discovery denied authorization.")
                if application_errors and status in (400, 401, 403, 404, 409, 422, 429):
                    if payload.get("apiVersion") == 1 or status in (401, 403, 429):
                        return {
                            "apiVersion": 1,
                            "httpStatus": status,
                            "code": payload.get("code") if payload.get("apiVersion") == 1 else None,
                        }
                if not 200 <= status < 300:
                    raise IdentityUnavailable("The identity service did not complete the request.")
                return payload
        except httpx.HTTPError:
            raise IdentityUnavailable("The identity service could not be reached.") from None


class Civitai:
    def __init__(self, client_id: str, redirect_uri: str, transport: Transport) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,160}", client_id):
            raise ValueError("Invalid Civitai OAuth client identifier.")
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.transport = transport

    def authorization_url(self, state: str, verifier: str, nonce: str) -> str:
        return f"{AUTH}/authorize?" + urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": f"openid offline_access {SCOPE}",
                "state": state,
                "code_challenge": b64(hashlib.sha256(verifier.encode()).digest()),
                "code_challenge_method": "S256",
                "nonce": nonce,
            }
        )

    def redeem(self, code: str, verifier: str) -> tuple[CivitaiGrant, str]:
        data = self.transport.exchange(
            "POST",
            f"{AUTH}/token",
            form={
                "grant_type": "authorization_code",
                "code": token(code),
                "code_verifier": verifier,
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
            },
        )
        return self._grant(data, None), token(data.get("id_token"), ASSERTION)

    def refresh(self, grant: CivitaiGrant) -> CivitaiGrant:
        if grant.refresh is None:
            raise IdentityDenied("Civitai requires a new sign-in.")
        data = self.transport.exchange(
            "POST",
            f"{AUTH}/token",
            form={
                "grant_type": "refresh_token",
                "refresh_token": token(grant.refresh),
                "client_id": self.client_id,
            },
        )
        return self._grant(data, grant)

    def _grant(
        self,
        data: dict[str, object],
        existing: CivitaiGrant | None,
    ) -> CivitaiGrant:
        duration = data.get("expires_in", 3600)
        if type(duration) is not int or not 0 < duration <= 86400:
            raise IdentityDenied("The provider grant expires at an unexpected time.")
        refresh = data.get("refresh_token", existing.refresh if existing else None)
        mask = data.get("scope")
        if isinstance(mask, list):
            # The registered v3 response can wrap the numeric scope. Its
            # first value is authoritative, never a union of later entries.
            mask = mask[0] if 0 < len(mask) <= 32 else None
        if isinstance(mask, str) and len(mask) <= 12 and mask.isascii() and mask.isdecimal():
            mask = int(mask)
        provided = mask if type(mask) is int and 0 <= mask < 2**53 else 0
        carry = existing if "scope" not in data else None
        return CivitaiGrant(
            access=token(data.get("access_token")),
            refresh=None if refresh is None else token(refresh),
            expires_at=int(time.time()) + duration,
            social_write=carry.social_write if carry else bool(provided & SOCIAL_WRITE),
            user_write=carry.user_write if carry else bool(provided & USER_WRITE),
            collections_read=carry.collections_read if carry else bool(provided & COLLECTIONS_READ),
            collections_write=carry.collections_write
            if carry
            else bool(provided & COLLECTIONS_WRITE),
        )

    def profile(self, grant: CivitaiGrant) -> tuple[int, str]:
        data = self.transport.exchange("GET", f"{AUTH}/userinfo", bearer=grant.access)
        identity = numeric_id(data.get("id") or data.get("sub"))
        if data.get("sub") is not None and numeric_id(data["sub"]) != identity:
            raise IdentityDenied("The account identity could not be verified.")
        username = data.get("username") or data.get("preferred_username")
        if (
            not isinstance(username, str)
            or not 0 < len(username) <= 200
            or not username.isprintable()
        ):
            raise IdentityDenied("The account profile could not be verified.")
        return identity, username

    def revoke(self, grant: CivitaiGrant, *, preserve: CivitaiGrant | None = None) -> None:
        retained = (preserve.access, preserve.refresh) if preserve else ()
        for kind, value in (("refresh_token", grant.refresh), ("access_token", grant.access)):
            if value is None or value in retained:
                continue
            try:
                self.transport.exchange(
                    "POST",
                    f"{AUTH}/revoke",
                    form={
                        "token": value,
                        "token_type_hint": kind,
                        "client_id": self.client_id,
                    },
                    allow_empty=True,
                )
            except IdentityDenied, IdentityUnavailable:
                continue


@dataclass(frozen=True)
class Challenge:
    challenge: str = field(repr=False)
    nonce: str = field(repr=False)
    expires_at: int
    key: str = field(repr=False)


def sign(encoded_key: str, message: str) -> str:
    key = serialization.load_der_private_key(
        base64.urlsafe_b64decode(encoded_key + "=" * ((-len(encoded_key)) % 4)),
        password=None,
    )
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise IdentityDenied("Discovery device key rejected.")
    r, s = utils.decode_dss_signature(key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
    return b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


class DiscoveryEdge:
    def __init__(self, endpoint: str, audience: str, transport: Transport) -> None:
        if EDGE_ENDPOINT.fullmatch(endpoint) is None:
            raise ValueError("Configure an HTTPS Supabase Community function endpoint.")
        self.endpoint = endpoint
        self.audience = audience
        self.transport = transport

    def challenge(self) -> Challenge:
        private = ec.generate_private_key(ec.SECP256R1())
        numbers = private.public_key().public_numbers()
        public = {
            "kty": "EC",
            "crv": "P-256",
            "x": b64(numbers.x.to_bytes(32, "big")),
            "y": b64(numbers.y.to_bytes(32, "big")),
        }
        data = self.transport.exchange(
            "POST",
            self.endpoint,
            body={
                "apiVersion": 2,
                "operation": "identityChallenge",
                "devicePublicKey": public,
            },
            timeout=2.5,
            identity_edge=True,
        )
        if data.get("apiVersion") == 2 and data.get("available") is False:
            raise IdentityUnavailable("Verified enrollment is temporarily unavailable.")
        if (
            data.get("apiVersion") != 2
            or data.get("audience") != self.audience
            or data.get("devicePublicKey") != public
        ):
            raise IdentityDenied("Discovery challenged an unexpected application or device.")
        challenge = token(data.get("challenge"))
        if len(challenge) > 1024:
            raise IdentityDenied("Discovery returned an invalid challenge.")
        return Challenge(
            challenge,
            token(data.get("nonce"), RANDOM_ID),
            expiry(data.get("expiresAt"), int(time.time()), 330),
            b64(
                private.private_bytes(
                    serialization.Encoding.DER,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            ),
        )

    def enroll(self, assertion: str, challenge: Challenge, expected: int) -> CloudGrant:
        proof = token(assertion, ASSERTION)
        if challenge.expires_at <= int(time.time()):
            raise IdentityDenied("The sign-in challenge expired.")
        data = self.transport.exchange(
            "POST",
            self.endpoint,
            body={
                "apiVersion": 2,
                "operation": "identityExchange",
                "challenge": challenge.challenge,
                "identityAssertion": proof,
                "deviceSignature": sign(
                    challenge.key, f"discovery-enroll-v1\n{challenge.challenge}\n{digest(proof)}"
                ),
            },
            identity_edge=True,
        )
        return self._session(data, expected, challenge.key)

    def renew(self, grant: CloudGrant, expected: int) -> CloudGrant:
        renewal = grant.renewal
        issued = int(time.time())
        if min(renewal.expires_at, renewal.absolute_expires_at) <= issued:
            raise IdentityDenied("The Discovery device authorization expired.")
        credential = token(renewal.credential, RENEWAL)
        request_id = token(renewal.pending_request, RANDOM_ID)
        nonce = secrets.token_urlsafe(32)
        data = self.transport.exchange(
            "POST",
            self.endpoint,
            body={
                "apiVersion": 2,
                "operation": "identityRenew",
                "credential": credential,
                "requestId": request_id,
                "attemptNonce": nonce,
                "issuedAt": issued,
                "signature": sign(
                    renewal.device_key,
                    f"discovery-renew-v1\n{digest(credential)}\n{request_id}\n{nonce}\n{issued}",
                ),
            },
            identity_edge=True,
        )
        return self._session(data, expected, renewal.device_key)

    def profile(self, grant: CloudGrant, expected: int) -> None:
        data = self.transport.exchange(
            "POST",
            self.endpoint,
            body={"apiVersion": 1, "operation": "status"},
            bearer=token(grant.session, SESSION),
            identity_edge=True,
        )
        member = data.get("member")
        if (
            data.get("apiVersion") != 1
            or not isinstance(member, dict)
            or numeric_id(member.get("id")) != expected
        ):
            raise IdentityDenied("Discovery could not verify the same account.")

    def revoke(self, grant: CloudGrant) -> None:
        try:
            self.transport.exchange(
                "POST",
                self.endpoint,
                body={"apiVersion": 1, "operation": "identityLogout"},
                bearer=token(grant.session, SESSION),
                allow_empty=True,
            )
        except IdentityDenied, IdentityUnavailable:
            pass

    def _session(self, data: dict[str, object], expected: int, key: str) -> CloudGrant:
        now = int(time.time())
        member, renewal = data.get("member"), data.get("renewal")
        if (
            data.get("apiVersion") != 2
            or not isinstance(member, dict)
            or type(member.get("id")) is not int
            or member.get("id") != expected
            or not isinstance(renewal, dict)
        ):
            raise IdentityDenied("Discovery could not verify the same account.")
        absolute = expiry(renewal.get("absoluteExpiresAt"), now, 90 * 86400 + 60)
        return CloudGrant(
            session=token(data.get("session"), SESSION),
            expires_at=expiry(data.get("expiresAt"), now, 43260),
            renewal=Renewal(
                credential=token(renewal.get("credential"), RENEWAL),
                expires_at=expiry(
                    renewal.get("expiresAt"), now, min(absolute - now, 30 * 86400 + 60)
                ),
                absolute_expires_at=absolute,
                device_key=key,
            ),
        )
