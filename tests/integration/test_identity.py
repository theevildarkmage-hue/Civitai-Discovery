from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from conftest import serve
from discovery_core.identity import (
    FLOW_CAPACITY,
    FLOW_START_WINDOW,
    FLOW_STARTS_PER_WINDOW,
    FLOW_TTL,
    SESSION_TTL,
)
from discovery_core.identity_http import LOCAL_SESSION, BrowserIdentity, make_identity
from discovery_core.identity_transport import (
    COLLECTIONS_READ,
    COLLECTIONS_WRITE,
    SOCIAL_WRITE,
    USER_WRITE,
    IdentityDenied,
    IdentityUnavailable,
    digest,
)
from discovery_core.network import NetworkPolicy
from discovery_core.vault import Vault, VaultError
from identity_harness import ACCESS, CLIENT, EDGE, MEMBER, REFRESH, ProviderFixture, authorize


def test_state_cancellation_replay_and_identity_lock(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    url, flow = auth.begin()
    state, code = fake.issue_code(url)
    with pytest.raises(IdentityDenied):
        auth.complete(flow, "z" * 43, code)
    with pytest.raises(IdentityDenied):
        auth.complete("b" * 43, state, code)
    assert fake.code_redeems == 0
    with pytest.raises(IdentityDenied, match="canceled"):
        auth.complete(flow, state, code, canceled=True)
    with pytest.raises(IdentityDenied):
        auth.complete(flow, state, code)
    fake.clock += 4
    browser = authorize(auth, fake)
    assert auth.status(browser).authenticated
    assert fake.enrolled == {MEMBER}
    assert "id_token" not in auth.vault.load().model_dump_json()
    raw = auth.vault.path.read_text(encoding="utf-8")
    assert ACCESS not in raw and REFRESH not in raw and browser not in raw
    assert digest(browser) in auth.vault.load().browser_sessions
    fake.clock += 4
    replacement = authorize(auth, fake)
    assert auth.status(replacement).authenticated and not auth.status(browser).authenticated
    assert fake.enrolled == {MEMBER}
    fake.clock += 4
    fake.member = MEMBER + 1
    with pytest.raises(IdentityDenied, match="another Civitai"):
        authorize(auth, fake)
    assert auth.vault.load().owner_id == MEMBER
    assert fake.enrolled == {MEMBER}


def test_rotated_provider_grant_is_persisted_before_a_restart_can_read_it(tmp_path: Path) -> None:
    pair = ("synthetic-rotated-access", "synthetic-rotated-refresh")
    fake = ProviderFixture(rotated_pair=pair)
    callback = "http://localhost:8907/oauth/callback"
    auth = fake.build(tmp_path, callback)
    browser = authorize(auth, fake)
    before = auth.vault.load()
    assert before.civitai is not None
    fake.clock = before.civitai.expires_at + 1
    assert auth.status(browser).authenticated
    assert fake.refreshes == 1
    reopened = fake.build(tmp_path, callback)
    durable = reopened.vault.load().civitai
    assert durable is not None and (durable.access, durable.refresh) == pair
    assert reopened.status(browser).authenticated and fake.refreshes == 1
    assert reopened.collection_credential() == (MEMBER, pair[0])


def test_separate_sign_in_flows_do_not_replace_or_consume_one_another(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    first_url, first = auth.begin()
    second_url, second = auth.begin()
    first_state, first_code = fake.issue_code(first_url)
    second_state, second_code = fake.issue_code(second_url)
    assert first != second and first_state != second_state
    with pytest.raises(IdentityDenied):
        auth.complete(second, first_state, first_code)
    assert fake.code_redeems == 0
    with pytest.raises(IdentityDenied, match="canceled"):
        auth.complete(second, second_state, second_code, canceled=True)
    browser = auth.complete(first, first_state, first_code)
    assert auth.status(browser).authenticated
    with pytest.raises(IdentityDenied):
        auth.complete(first, first_state, first_code)
    with pytest.raises(IdentityDenied):
        auth.complete(second, second_state, second_code)
    assert fake.code_redeems == 1


def test_known_browser_keeps_a_bounded_sign_in_slot_when_public_slots_are_full(
    tmp_path: Path,
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    known = authorize(auth, fake)
    for offset in range(0, FLOW_CAPACITY, FLOW_STARTS_PER_WINDOW):
        fake.clock += FLOW_START_WINDOW + 1
        for _ in range(min(FLOW_STARTS_PER_WINDOW, FLOW_CAPACITY - offset)):
            auth.begin()
    with pytest.raises(IdentityUnavailable):
        auth.begin()
    with pytest.raises(IdentityUnavailable):
        auth.begin("z" * 43)
    assert auth.begin(known)[0]
    assert auth.begin(known)[0]
    with pytest.raises(IdentityUnavailable):
        auth.begin(known)


def test_start_rate_expiration_and_pending_flow_capacity_are_bounded(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    starts = [auth.begin() for _ in range(FLOW_STARTS_PER_WINDOW)]
    with pytest.raises(IdentityUnavailable):
        auth.begin()
    assert fake.challenge_calls == FLOW_STARTS_PER_WINDOW
    for index in range(FLOW_STARTS_PER_WINDOW, FLOW_CAPACITY):
        if index % FLOW_STARTS_PER_WINDOW == 0:
            fake.clock += FLOW_START_WINDOW
        starts.append(auth.begin())
    fake.clock += FLOW_START_WINDOW
    with pytest.raises(IdentityUnavailable):
        auth.begin()
    assert fake.challenge_calls == FLOW_CAPACITY
    fake.clock += FLOW_TTL
    expired_url, expired_flow = starts[0]
    state, code = fake.issue_code(expired_url)
    with pytest.raises(IdentityDenied):
        auth.complete(expired_flow, state, code)
    assert fake.code_redeems == 0
    assert auth.begin()


def test_pending_enrollment_cancellation_keeps_another_browser_pending(tmp_path: Path) -> None:
    fake = ProviderFixture(cloud_down=True)
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    first = authorize(auth, fake)
    second = authorize(auth, fake)
    for browser in (first, second):
        assert auth.status(browser).blocked == "enrollment-pending"
    fake.clock += 36
    fake.cloud_down = False
    assert auth.status(first).blocked == "enrollment-ready"
    assert auth.status(second).blocked == "enrollment-ready"
    url, flow = auth.begin(first)
    state, code = fake.issue_code(url)
    assert auth.logout(first).outcome == "pending-canceled"
    with pytest.raises(IdentityDenied):
        auth.complete(flow, state, code)
    assert fake.code_redeems == 2
    assert auth.status(second).blocked == "enrollment-ready"
    url, flow = auth.begin(second)
    state, code = fake.issue_code(url)
    accepted = auth.complete(flow, state, code)
    assert auth.status(accepted).authenticated


@pytest.mark.parametrize("provider_down", [False, True])
def test_expired_current_session_can_withdraw_but_cannot_authenticate(
    tmp_path: Path, provider_down: bool
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    displaced = authorize(auth, fake)
    fake.clock += 4
    browser = authorize(auth, fake)
    assert auth.collection_credential() is not None
    fake.clock += SESSION_TTL + 1
    assert not auth.status(browser).authenticated
    assert not auth.active_local_owner()

    for unbound in (None, "invalid", "z" * 43, displaced):
        assert auth.logout(unbound).outcome == "no-matching-session"
        assert auth.vault.load().civitai is not None
        assert fake.logout_calls == 0

    fake.civitai_down = fake.cloud_down = provider_down
    result = auth.logout(browser)
    assert result.outcome == "withdrawn"
    auth.revoke(result.grants)
    record = auth.vault.load()
    assert record.owner_id == MEMBER
    assert record.civitai is None and record.cloud is None
    assert not record.browser_sessions
    assert auth.collection_credential() is None
    assert fake.logout_calls == (0 if provider_down else 3)
    assert auth.logout(browser).outcome == "no-matching-session"


def test_pending_session_sign_out_ends_enrollment_retry(tmp_path: Path) -> None:
    fake = ProviderFixture(cloud_down=True)
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    pending = authorize(auth, fake)
    assert auth.status(pending).blocked == "enrollment-pending"
    disposed = fake.logout_calls
    assert disposed == 2
    assert auth.logout("z" * 43).outcome == "no-matching-session"
    assert auth.status(pending).blocked == "enrollment-pending"
    assert auth.logout(pending).outcome == "pending-canceled"
    assert auth.status(pending).blocked != "enrollment-pending"
    assert not auth.vault.path.exists()
    assert fake.logout_calls == disposed


@pytest.mark.parametrize("provider_reissues", [False, True])
def test_rejected_account_revokes_only_the_new_grant(
    tmp_path: Path, provider_reissues: bool
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    browser = authorize(auth, fake)
    old = auth.vault.load()
    # The fixture normally reissues the same tokens, so bind a distinct prior grant.
    assert old.civitai is not None
    saved = (
        old
        if provider_reissues
        else old.model_copy(
            update={
                "civitai": old.civitai.model_copy(
                    update={"access": "prior-fixture-access", "refresh": "prior-fixture-refresh"}
                )
            }
        )
    )
    auth.vault.save(saved)
    fake.clock += 4
    fake.member += 1
    with pytest.raises(IdentityDenied, match="another Civitai"):
        authorize(auth, fake)
    assert fake.logout_calls == (0 if provider_reissues else 2)
    assert set(fake.revoked_tokens) == (set() if provider_reissues else {ACCESS, REFRESH})
    assert auth.vault.load() == saved
    assert digest(browser) in auth.vault.load().browser_sessions


def test_outages_never_turn_denial_into_offline_access(tmp_path: Path) -> None:
    fake = ProviderFixture(cloud_down=True)
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    pending = authorize(auth, fake)
    assert not auth.status(pending).authenticated
    assert auth.status(pending).blocked == "enrollment-pending"
    assert fake.profile_reads == 1 and not fake.enrolled
    assert auth.vault.load().owner_id is None
    fake.cloud_down = False
    fake.clock += 4
    browser = authorize(auth, fake)
    fake.cloud_down = True
    fake.clock += 901
    state = auth.status(browser)
    assert state.authenticated and state.cloud == "unavailable"
    requests = fake.edge_operations.count("status")
    assert auth.status(browser).cloud == "unavailable"
    assert fake.edge_operations.count("status") == requests
    fake.cloud_down = False
    fake.clock += 36
    assert auth.status(browser).cloud == "online"

    fake.civitai_down = True
    fake.clock += 61
    assert auth.status(browser).blocked == "civitai-unavailable"
    fake.civitai_down = False
    fake.clock += 16
    assert auth.status(browser).authenticated
    fake.denied = True
    fake.clock += 901
    assert auth.status(browser).blocked == "verification-required"
    fake.denied = False
    fake.cloud_down = True
    assert not auth.status(browser).authenticated


def test_failed_enrollment_does_not_replay_proof_and_waits_for_fresh_consent(
    tmp_path: Path,
) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    start, flow = auth.begin()
    state, code = fake.issue_code(start)
    fake.cloud_down = True
    browser = auth.complete(flow, state, code)
    assert auth.status(browser).blocked == "enrollment-pending"
    assert not auth.vault.path.exists() and not fake.enrolled
    fake.clock += 31
    fake.cloud_down = False
    assert auth.status(browser).blocked == "enrollment-ready"
    assert fake.edge_operations.count("identityExchange") == 1
    start, flow = auth.begin(browser)
    state, code = fake.issue_code(start)
    assert auth.status(auth.complete(flow, state, code)).authenticated
    assert fake.profile_reads == 2
    assert fake.enrolled == {MEMBER}


def test_provider_reauthentication_can_resume_a_previously_enrolled_account_offline(
    tmp_path: Path,
) -> None:
    fake = ProviderFixture(issue_refresh=False)
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    browser = authorize(auth, fake)
    record = auth.vault.load()
    assert record.civitai and record.cloud
    auth.vault.save(
        record.model_copy(
            update={"civitai": record.civitai.model_copy(update={"expires_at": fake.clock + 1})}
        )
    )
    fake.clock += 4
    fake.cloud_down = True
    assert auth.status(browser).blocked == "verification-required"
    assert auth.vault.load().cloud == record.cloud
    browser = authorize(auth, fake)
    result = auth.status(browser)
    assert result.authenticated and result.cloud == "unavailable"
    assert not auth.community_credential(MEMBER)
    assert fake.edge_operations.count("identityExchange") == 1


def test_serialized_refresh_and_device_retry_identity(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    browser = authorize(auth, fake)
    record = auth.vault.load()
    assert record.civitai and record.cloud
    auth.vault.save(
        record.model_copy(
            update={
                "civitai": record.civitai.model_copy(update={"expires_at": fake.clock + 1}),
                "cloud": record.cloud.model_copy(update={"expires_at": fake.clock + 1}),
            }
        )
    )
    fake.clock += 2
    fake.cloud_down = True
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: auth.status(browser), range(8)))
    assert all(result.authenticated and result.cloud == "unavailable" for result in results)
    assert fake.refreshes == 1
    assert len(fake.rotation_receipts) == 1
    staged = auth.vault.load()
    assert staged.cloud and staged.cloud.renewal.pending_request == fake.rotation_receipts[0][0]
    fake.clock += 36
    fake.cloud_down = False
    assert auth.status(browser).cloud == "online"
    assert fake.rotation_receipts[0][0] == fake.rotation_receipts[1][0]
    assert fake.rotation_receipts[0][1] != fake.rotation_receipts[1][1]
    credentials = auth.logout(browser)
    assert not auth.status(browser).authenticated
    assert credentials.outcome == "withdrawn"
    auth.revoke(credentials.grants)
    assert fake.logout_calls == 3
    assert auth.vault.load().owner_id == MEMBER
    assert auth.vault.load().civitai is None


def test_provider_scopes_stay_independent_and_cannot_be_inferred(tmp_path: Path) -> None:
    fake = ProviderFixture(
        initial_scope=[str(SOCIAL_WRITE | COLLECTIONS_READ), str(USER_WRITE | COLLECTIONS_WRITE)]
    )
    identity = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    browser = authorize(identity, fake)
    state = identity.status(browser)
    assert state.authenticated and state.social_write and state.collections_read
    assert not state.user_write and not state.collections_write
    assert identity.provider_credential(MEMBER, "collections_read") == (MEMBER, ACCESS)
    assert identity.provider_credential(MEMBER, "collections_write") is None
    assert identity.provider_credential(MEMBER, "user_write") is None
    assert identity.provider_credential(MEMBER + 1, "collections_read") is None

    def renew() -> None:
        record = identity.vault.load()
        assert record.civitai
        identity.vault.save(
            record.model_copy(
                update={"civitai": record.civitai.model_copy(update={"expires_at": fake.clock + 1})}
            )
        )
        fake.clock += 2
        assert identity.status(browser).authenticated

    renew()
    assert identity.status(browser).collections_read
    assert identity.provider_credential(MEMBER, "collections_write") is None
    fake.refreshed_scope = USER_WRITE | COLLECTIONS_WRITE
    renew()
    state = identity.status(browser)
    assert state.user_write and state.collections_write
    assert not state.social_write and not state.collections_read
    assert identity.provider_credential(MEMBER, "collections_read") is None
    assert identity.provider_credential(MEMBER, "user_write") == (MEMBER, ACCESS)
    fake.refreshed_scope = "invalid-scope"
    renew()
    assert identity.provider_credential(MEMBER, "user_write") is None
    identity.logout(browser)
    assert identity.provider_credential(MEMBER, "collections_write") is None


def test_vault_rejects_tampering_and_colocated_key(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    authorize(auth, fake)
    other = Vault(auth.vault.path, b"z" * 32)
    with pytest.raises(VaultError, match="could not be verified"):
        other.load()
    with pytest.raises(VaultError, match="separately"):
        Vault.from_key_file(tmp_path, tmp_path / "key.bin")
    text = auth.vault.path.read_bytes()
    auth.vault.path.write_bytes(text + b"!")
    with pytest.raises(VaultError):
        auth.vault.load()


def test_access_only_provider_requires_relogin_at_expiry(tmp_path: Path) -> None:
    fake = ProviderFixture(issue_refresh=False)
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    browser = authorize(auth, fake)
    grant = auth.vault.load().civitai
    assert grant is not None and grant.refresh is None
    fake.clock = grant.expires_at - 1
    assert auth.status(browser).authenticated
    fake.clock += 1
    assert auth.status(browser).blocked == "verification-required"
    assert auth.collection_credential() is None
    assert fake.refreshes == 0


def test_idle_profile_owner_check_never_renews_or_enrolls_an_account(tmp_path: Path) -> None:
    fake = ProviderFixture()
    auth = fake.build(tmp_path, "http://localhost:8907/oauth/callback")
    assert auth.active_local_owner() is None
    browser = authorize(auth, fake)
    vault = auth.vault.load()
    assert vault.civitai is not None
    fake.clock = vault.civitai.expires_at
    before = (fake.refreshes, fake.profile_reads, tuple(fake.edge_operations))
    assert auth.active_local_owner() == MEMBER
    assert (fake.refreshes, fake.profile_reads, tuple(fake.edge_operations)) == before
    browser_expiry = vault.browser_sessions[digest(browser)]
    fake.clock = browser_expiry
    assert auth.active_local_owner() is None
    assert (fake.refreshes, fake.profile_reads, tuple(fake.edge_operations)) == before


def test_remote_callback_is_exact_and_never_legacy_loopback(tmp_path: Path) -> None:
    network = NetworkPolicy.remote("https://discovery.test", tls=False, port=8907)
    for redirect in ("http://localhost:8765/oauth/callback", "https://other.test/oauth/callback"):
        with pytest.raises(ValueError, match="exact registered server origin"):
            make_identity(tmp_path, tmp_path / "key.bin", CLIENT, redirect, EDGE, network)


def test_auth_http_rejects_spoofed_account_csrf_duplicate_state_and_replay(tmp_path: Path) -> None:
    from contextlib import contextmanager

    fake = ProviderFixture()
    started = contextmanager(serve)
    with started(
        tmp_path,
        fixtures=False,
        identity_factory=lambda callback: BrowserIdentity(
            fake.build(tmp_path, callback), secure=False
        ),
    ) as app:
        with httpx.Client(base_url=app.url, trust_env=False, follow_redirects=False) as client:
            assert (
                client.get("/api/settings", headers={"X-Account-Id": str(MEMBER)}).status_code
                == 401
            )
            assert (
                client.post(
                    "/api/auth/start", headers={"Origin": "https://outside.test"}
                ).status_code
                == 403
            )
            valid = {"Origin": app.url}
            started_flow = client.post("/api/auth/start", headers=valid)
            assert started_flow.status_code == 200
            assert "HttpOnly" in started_flow.headers["set-cookie"]
            state, code = fake.issue_code(started_flow.json()["location"])
            path = "/oauth/callback?" + urlencode({"state": state, "code": code})
            with httpx.Client(base_url=app.url, trust_env=False) as outsider:
                assert outsider.get(path).headers["location"] == "/?signin=failed"
            assert client.get(path + "&state=duplicate").headers["location"] == "/?signin=failed"
            assert fake.code_redeems == 0
            completed = client.get(path)
            assert completed.status_code == 303 and completed.headers["location"] == "/"
            cookie = completed.headers.get_list("set-cookie")[0]
            assert (
                cookie.startswith(LOCAL_SESSION + "=")
                and "HttpOnly" in cookie
                and "SameSite=lax" in cookie
            )
            assert client.get("/api/settings").status_code == 200
            assert client.get(path).headers["location"] == "/?signin=failed"
            assert fake.code_redeems == 1
            assert client.post("/api/auth/logout").status_code == 403
            assert client.post("/api/auth/logout", headers=valid).json() == {"outcome": "withdrawn"}
            unmatched = client.post("/api/auth/logout", headers=valid)
            assert unmatched.status_code == 409
            assert unmatched.json() == {"outcome": "no-matching-session"}
            assert client.get("/api/settings").status_code == 401
