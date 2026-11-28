from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from discovery_core.community import _quota
from discovery_core.community_wire import CommunityError, CommunityWire
from discovery_core.identity_transport import (
    DiscoveryEdge,
    IdentityDenied,
    IdentityUnavailable,
    Transport,
)
from identity_harness import CLIENT, EDGE, MEMBER, ProviderFixture, authorize


@pytest.mark.parametrize(
    ("status", "payload", "expected"),
    [
        (429, {"apiVersion": 1, "code": "RATE_LIMITED"}, "busy"),
        (403, {"apiVersion": 1, "code": "READ_ONLY"}, "read-only"),
        (403, {}, "denied"),
        (401, {}, "reconnect"),
        (400, {"apiVersion": 1, "code": "INVALID_ARTWORK"}, "artwork-unavailable"),
        (422, {"apiVersion": 1, "code": "CONTENT_FILTERED"}, "artwork-unavailable"),
        (400, {"apiVersion": 1, "code": "INVALID_REQUEST"}, "invalid-request"),
        (409, {"apiVersion": 1, "code": "MEMBER_QUOTA"}, "member-quota"),
        (409, {"apiVersion": 1, "code": "DUPLICATE"}, "duplicate"),
        (503, {"apiVersion": 1, "code": "BETA_DISABLED"}, "unavailable"),
    ],
)
def test_community_wire_preserves_definitive_errors(
    tmp_path: Path, status: int, payload: dict[str, object], expected: str
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    authorize(auth, fake)
    calls = 0

    def provider(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.method == "POST" and str(request.url) == EDGE
        calls += 1
        return httpx.Response(status, json=payload)

    edge = DiscoveryEdge(EDGE, CLIENT, Transport(httpx.MockTransport(provider)))
    wire = CommunityWire(edge, lambda owner: auth.vault.load().cloud if owner == MEMBER else None)
    with pytest.raises(CommunityError, match=f"^{expected}$"):
        wire.request(MEMBER, "recommend", {"requestId": "synthetic-fixture"})
    assert calls == 1


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (403, b"Forbidden", "denied"),
        (403, b'{"code":"READ_ONLY"}', "denied"),
        (403, b'{"apiVersion":2,"code":"READ_ONLY"}', "denied"),
        (200, b"[" * 2_048 + b"]" * 2_048, "unavailable"),
    ],
)
def test_community_wire_rejects_invalid_application_envelopes(
    tmp_path: Path, status: int, body: bytes, expected: str
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    authorize(auth, fake)
    engine = httpx.MockTransport(lambda _: httpx.Response(status, content=body))
    edge = DiscoveryEdge(EDGE, CLIENT, Transport(engine))
    wire = CommunityWire(edge, lambda owner: auth.vault.load().cloud if owner == MEMBER else None)
    with pytest.raises(CommunityError, match=f"^{expected}$"):
        wire.request(MEMBER, "status", {})


def test_community_wire_normalizes_a_decoder_depth_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    authorize(auth, fake)

    def bounded_decoder(body: bytes) -> None:
        assert body == b"[]"
        raise RecursionError("fixture decoder depth limit")

    monkeypatch.setattr(
        "discovery_core.identity_transport.json", SimpleNamespace(loads=bounded_decoder)
    )
    engine = httpx.MockTransport(lambda _: httpx.Response(200, content=b"[]"))
    edge = DiscoveryEdge(EDGE, CLIENT, Transport(engine))
    wire = CommunityWire(edge, lambda owner: auth.vault.load().cloud if owner == MEMBER else None)
    with pytest.raises(CommunityError, match="^unavailable$"):
        wire.request(MEMBER, "status", {})


def test_quota_normalizes_v3_unlimited_and_rejects_unconfirmed_exceptions() -> None:
    reset = "2026-11-30T00:00:00+00:00"
    assert _quota({"used": 3, "limit": 5, "resetsAt": reset})["limit"] == 5
    assert _quota({"used": 4, "limit": None, "unlimited": True, "resetsAt": reset}) == {
        "used": 4,
        "limit": None,
        "resetsAt": reset,
    }
    for impossible in (
        {"used": 0, "limit": None},
        {"used": 999_999_999, "limit": None, "unlimited": True},
        {"used": 6, "limit": 5},
        {"used": 1, "limit": True},
        {"used": 1, "limit": None, "unlimited": "true"},
        {"used": 1, "limit": 10_001},
        {"used": 1, "limit": None, "unlimited": True, "remaining": 0},
        {"used": 1, "limit": 5, "unlimited": True},
    ):
        with pytest.raises(CommunityError):
            _quota({**impossible, "resetsAt": reset})


@pytest.mark.parametrize(
    ("status", "payload", "error"),
    [
        (400, {"apiVersion": 2, "code": "AUTH_EXPIRED"}, IdentityDenied),
        (422, {"apiVersion": 2, "code": "FORBIDDEN"}, IdentityDenied),
        (400, {"apiVersion": 2, "code": "UNKNOWN"}, IdentityUnavailable),
        (429, {"apiVersion": 2, "code": "RATE_LIMITED"}, IdentityUnavailable),
    ],
)
def test_edge_identity_denials_never_become_cached_outage_access(
    tmp_path: Path, status: int, payload: dict[str, object], error: type[RuntimeError]
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    authorize(auth, fake)
    grant = auth.vault.load().cloud
    assert grant is not None
    transport = Transport(httpx.MockTransport(lambda _: httpx.Response(status, json=payload)))
    with pytest.raises(error):
        DiscoveryEdge(EDGE, CLIENT, transport).profile(grant, MEMBER)
