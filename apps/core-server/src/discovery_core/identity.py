"""Single-account browser sessions and coordinated provider renewal."""

import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Literal

from .identity_models import CivitaiGrant, CivitaiPermission, CloudGrant, VaultRecord
from .identity_transport import (
    RANDOM_ID,
    Challenge,
    Civitai,
    DiscoveryEdge,
    IdentityDenied,
    IdentityUnavailable,
    digest,
)
from .vault import Vault, VaultError

FLOW_TTL = 300
FLOW_CAPACITY = 16
FLOW_STARTS_PER_WINDOW = 4
FLOW_START_WINDOW = 12
KNOWN_FLOW_CAPACITY = 2
SESSION_TTL = 8 * 3600
WITHDRAWAL_TTL = 30 * 24 * 3600
CIVITAI_POSITIVE_TTL = 60
CLOUD_POSITIVE_TTL = 900
CLOUD_BACKOFF = (30, 60, 120, 300, 900)
PENDING_TTL = 1800


@dataclass(frozen=True)
class PendingFlow:
    state: str = field(repr=False)
    browser: str = field(repr=False)
    verifier: str = field(repr=False)
    challenge: Challenge | None = field(repr=False)
    expires_at: int
    required_owner: int | None = field(default=None, repr=False)
    pending_browser: str | None = field(default=None, repr=False)
    enrollment_denied: bool = False
    reserved: bool = False


@dataclass(frozen=True)
class PendingEnrollment:
    browser: str = field(repr=False)
    owner: int = field(repr=False)
    expires_at: int
    retry_at: int
    failures: int = 1
    ready: Challenge | None = field(default=None, repr=False)
    denied: bool = False


@dataclass(frozen=True)
class SessionState:
    authenticated: bool = False
    cloud: Literal["online", "unavailable", "signed-out"] = "signed-out"
    blocked: Literal[
        "",
        "civitai-unavailable",
        "verification-required",
        "enrollment-pending",
        "enrollment-ready",
        "enrollment-disabled",
    ] = ""
    owner_id: int | None = field(default=None, repr=False)
    owner_name: str | None = field(default=None, repr=False)
    social_write: bool = False
    user_write: bool = False
    collections_read: bool = False
    collections_write: bool = False
    recovery_session: bool = False


@dataclass(frozen=True)
class Withdrawal:
    outcome: Literal["withdrawn", "pending-canceled", "no-matching-session"]
    grants: tuple[CivitaiGrant | None, CloudGrant | None] = field(default=(None, None), repr=False)


class Identity:
    def __init__(
        self,
        provider: Civitai,
        edge: DiscoveryEdge | None,
        vault: Vault,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.provider = provider
        self.edge = edge
        self.vault = vault
        self.clock = clock
        self.lock = threading.Lock()
        self.flows: dict[str, PendingFlow] = {}
        self.pending: dict[str, PendingEnrollment] = {}
        self.flow_starts: deque[float] = deque()
        self.known_flow_starts: deque[float] = deque()
        self.memory_update: VaultRecord | None = None
        self.civitai_until = 0
        self.civitai_retry = 0
        self.cloud_until = 0
        self.cloud_retry = 0
        self.cloud_failures = 0
        self.on_provider_verified: Callable[[], None] = lambda: None
        self.collection_epoch = object()

    def begin(self, pending_session: str | None = None) -> tuple[str, str]:
        with self.lock:
            now = int(self.clock())
            self.flows = {key: flow for key, flow in self.flows.items() if flow.expires_at > now}
            instant = self.clock()
            pending = self._pending_for(pending_session, now)
            known = pending is not None
            if not known and pending_session and RANDOM_ID.fullmatch(pending_session):
                known = self._load().browser_sessions.get(digest(pending_session), 0) > now
            starts = self.known_flow_starts if known else self.flow_starts
            capacity = KNOWN_FLOW_CAPACITY if known else FLOW_CAPACITY
            rate = KNOWN_FLOW_CAPACITY if known else FLOW_STARTS_PER_WINDOW
            while starts and starts[0] <= instant - FLOW_START_WINDOW:
                starts.popleft()
            in_progress = sum(flow.reserved == known for flow in self.flows.values())
            if in_progress >= capacity or len(starts) >= rate:
                raise IdentityUnavailable("Please wait before trying sign-in again.")
            starts.append(instant)
            challenge = (
                pending.ready
                if pending and pending.ready and pending.ready.expires_at > now
                else None
            )
            enrollment_denied = False
            if (
                challenge is None
                and self.edge is not None
                and (not pending or pending.retry_at <= now)
            ):
                try:
                    challenge = self.edge.challenge()
                except IdentityUnavailable:
                    pass
                except IdentityDenied:
                    enrollment_denied = True
            if pending and challenge is not None:
                self.pending[pending.browser] = replace(
                    pending, ready=None, retry_at=now + FLOW_TTL
                )
            flow = PendingFlow(
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(64),
                challenge,
                now + FLOW_TTL,
                pending.owner if pending else None,
                pending.browser if pending else None,
                enrollment_denied,
                known,
            )
            self.flows[flow.browser] = flow
            return self.provider.authorization_url(
                flow.state,
                flow.verifier,
                challenge.nonce if challenge else secrets.token_urlsafe(32),
            ), flow.browser

    def complete(
        self,
        browser: str | None,
        state: str,
        code: str | None,
        *,
        canceled: bool = False,
        withdrawal: str | None = None,
    ) -> str:
        with self.lock:
            if (
                not browser
                or RANDOM_ID.fullmatch(browser) is None
                or RANDOM_ID.fullmatch(state) is None
            ):
                raise IdentityDenied("Sign-in did not match the initiating browser.")
            flow = self.flows.get(browser)
            if not flow or not secrets.compare_digest(state, flow.state):
                raise IdentityDenied("Sign-in did not match the initiating browser.")
            del self.flows[browser]
            if flow.expires_at <= self.clock():
                raise IdentityDenied("Sign-in did not match the initiating browser.")
            if canceled or not code:
                raise IdentityDenied("Sign-in was canceled.")
            if flow.pending_browser is not None:
                pending = self.pending.get(flow.pending_browser)
                if pending is None or pending.expires_at <= self.clock():
                    raise IdentityDenied("Enrollment consent is no longer active.")
            prior = self._load()
            grant, assertion = self.provider.redeem(code, flow.verifier)
            accepted = False
            new_cloud: CloudGrant | None = None
            try:
                member, username = self.provider.profile(grant)
                if any(
                    owner is not None and owner != member
                    for owner in (prior.owner_id, flow.required_owner)
                ):
                    raise IdentityDenied("This installation belongs to another Civitai account.")
                now = int(self.clock())
                session = secrets.token_urlsafe(32)
                try:
                    self.on_provider_verified()
                except OSError:
                    pass
                denied = flow.enrollment_denied
                if (
                    self.edge is not None
                    and flow.challenge is not None
                    and flow.challenge.expires_at > now
                ):
                    try:
                        cloud = self.edge.enroll(assertion, flow.challenge, member)
                    except IdentityUnavailable:
                        # The write may have committed. Never replay a possibly consumed assertion.
                        pass
                    except IdentityDenied:
                        denied = True
                    else:
                        new_cloud = cloud
                        self._accept(
                            member,
                            username,
                            grant,
                            cloud,
                            digest(session),
                            now,
                            withdrawal=withdrawal,
                        )
                        accepted = True
                        return session
                if not denied and prior.cloud is not None and prior.owner_id == member:
                    self._accept(
                        member,
                        username,
                        grant,
                        prior.cloud,
                        digest(session),
                        now,
                        online=False,
                        withdrawal=withdrawal,
                    )
                    accepted = True
                    return session
                if denied and prior.cloud is not None:
                    self._clear_browser()
                self.pending = {
                    key: entry for key, entry in self.pending.items() if entry.expires_at > now
                }
                if flow.pending_browser:
                    self.pending.pop(flow.pending_browser, None)
                if len(self.pending) >= FLOW_CAPACITY:
                    raise IdentityUnavailable("Please wait before trying sign-in again.")
                session_digest = digest(session)
                self.pending[session_digest] = PendingEnrollment(
                    session_digest,
                    member,
                    now + PENDING_TTL,
                    now + CLOUD_BACKOFF[0],
                    denied=denied,
                )
                return session
            finally:
                if not accepted:
                    # Rejected or pending flows never keep unused grants. Do not
                    # revoke an unchanged token still backing the prior account.
                    if (
                        new_cloud is not None
                        and self.edge is not None
                        and (prior.cloud is None or prior.cloud.session != new_cloud.session)
                    ):
                        self.edge.revoke(new_cloud)
                    self.provider.revoke(grant, preserve=prior.civitai)

    def _accept(
        self,
        owner: int,
        username: str,
        grant: CivitaiGrant,
        cloud: CloudGrant,
        session: str,
        now: int,
        *,
        online: bool = True,
        withdrawal: str | None = None,
    ) -> None:
        self._save(
            VaultRecord(
                owner_id=owner,
                username=username,
                civitai=grant,
                cloud=cloud,
                browser_sessions={session: now + SESSION_TTL},
                withdrawal_digest=digest(withdrawal) if withdrawal is not None else None,
                withdrawal_expires_at=now + WITHDRAWAL_TTL if withdrawal is not None else 0,
            )
        )
        self.pending.clear()
        self.collection_epoch = object()
        self.civitai_until = min(now + CIVITAI_POSITIVE_TTL, grant.expires_at)
        self.cloud_until = min(now + CLOUD_POSITIVE_TTL, cloud.expires_at) if online else 0
        self.civitai_retry = 0
        self.cloud_retry = 0 if online else now + CLOUD_BACKOFF[0]
        self.cloud_failures = 0 if online else 1

    def _pending_for(self, raw_session: str | None, now: int) -> PendingEnrollment | None:
        if not raw_session or RANDOM_ID.fullmatch(raw_session) is None:
            return None
        key = digest(raw_session)
        pending = self.pending.get(key)
        if pending is not None and pending.expires_at <= now:
            del self.pending[key]
            return None
        return pending

    def _pending_status(self, pending: PendingEnrollment, now: int) -> SessionState:
        if pending.denied:
            return SessionState(blocked="verification-required")
        if self.edge is None:
            return SessionState(blocked="enrollment-disabled")
        if pending.ready and pending.ready.expires_at > now:
            return SessionState(cloud="unavailable", blocked="enrollment-ready")
        if pending.retry_at <= now:
            try:
                challenge = self.edge.challenge()
            except IdentityUnavailable:
                index = min(pending.failures, len(CLOUD_BACKOFF) - 1)
                pending = replace(
                    pending,
                    retry_at=now + CLOUD_BACKOFF[index] + secrets.randbelow(6),
                    failures=min(index + 1, len(CLOUD_BACKOFF)),
                )
            except IdentityDenied:
                # Never treat explicit denial as a cloud outage or grant local access.
                self.pending[pending.browser] = replace(pending, denied=True)
                return SessionState(blocked="verification-required")
            else:
                self.pending[pending.browser] = replace(pending, ready=challenge)
                return SessionState(cloud="unavailable", blocked="enrollment-ready")
        self.pending[pending.browser] = pending
        return SessionState(cloud="unavailable", blocked="enrollment-pending")

    def status(self, raw_session: str | None) -> SessionState:
        if raw_session is None or RANDOM_ID.fullmatch(raw_session) is None:
            return SessionState()
        with self.lock:
            bound = False
            try:
                record = self._load()
                now = int(self.clock())
                pending = self._pending_for(raw_session, now)
                if pending is not None:
                    return self._pending_status(pending, now)
                if (
                    record.browser_sessions.get(digest(raw_session), 0) <= now
                    or record.owner_id is None
                    or record.civitai is None
                    or record.cloud is None
                ):
                    return SessionState()
                bound = True
                if self.civitai_retry > now:
                    return SessionState(blocked="civitai-unavailable", recovery_session=True)
                record = self._civitai(record, now)
            except IdentityUnavailable:
                self.civitai_retry = int(self.clock()) + 15
                return SessionState(blocked="civitai-unavailable", recovery_session=bound)
            except VaultError:
                return SessionState(blocked="civitai-unavailable", recovery_session=bound)
            except IdentityDenied:
                self._clear_provider()
                return SessionState(blocked="verification-required", recovery_session=bound)
            try:
                cloud_ok = self._cloud(record, now)
            except IdentityDenied:
                self._clear_browser()
                return SessionState(blocked="verification-required", recovery_session=bound)
            except VaultError:
                return SessionState(blocked="verification-required")
            return SessionState(
                True,
                "online" if cloud_ok else "unavailable",
                owner_id=record.owner_id,
                owner_name=record.username,
                social_write=bool(record.civitai and record.civitai.social_write),
                user_write=bool(record.civitai and record.civitai.user_write),
                collections_read=bool(record.civitai and record.civitai.collections_read),
                collections_write=bool(record.civitai and record.civitai.collections_write),
            )

    def _civitai(self, record: VaultRecord, now: int) -> VaultRecord:
        grant = record.civitai
        if grant is None or record.owner_id is None:
            raise IdentityDenied("Civitai access is not signed in.")
        if self.civitai_until > now and grant.expires_at > now:
            return record
        if grant.refresh is None and grant.expires_at <= now:
            raise IdentityDenied("Civitai requires a new sign-in.")
        refreshed = grant.refresh is not None and grant.expires_at <= now + 120
        if refreshed:
            record = self._renew_civitai(record, grant)
            grant = record.civitai
            assert grant is not None
        try:
            member, _ = self.provider.profile(grant)
        except IdentityDenied:
            if refreshed or grant.refresh is None:
                raise
            record = self._renew_civitai(record, grant)
            grant = record.civitai
            assert grant is not None
            member, _ = self.provider.profile(grant)
        if member != record.owner_id:
            raise IdentityDenied("Civitai returned a different account.")
        self.civitai_until = min(now + CIVITAI_POSITIVE_TTL, grant.expires_at)
        return record

    def _renew_civitai(self, record: VaultRecord, grant: CivitaiGrant) -> VaultRecord:
        refreshed = record.model_copy(update={"civitai": self.provider.refresh(grant)})
        self._save(refreshed)
        return refreshed

    def _cloud(self, record: VaultRecord, now: int) -> bool:
        cloud = record.cloud
        expected = record.owner_id
        if cloud is None or expected is None:
            raise IdentityDenied("Discovery verification is unavailable.")
        if self.edge is None:
            return False
        if self.cloud_retry > now:
            return False
        if self.cloud_until > now and cloud.expires_at > now:
            return True
        try:
            if cloud.expires_at <= now + 120:
                if cloud.renewal.pending_request is None:
                    pending = cloud.renewal.model_copy(
                        update={"pending_request": secrets.token_urlsafe(32)}
                    )
                    cloud = cloud.model_copy(update={"renewal": pending})
                    record = record.model_copy(update={"cloud": cloud})
                    self._save(record)
                cloud = self.edge.renew(cloud, expected)
                self._save(record.model_copy(update={"cloud": cloud}))
            else:
                self.edge.profile(cloud, expected)
        except IdentityUnavailable:
            index = min(self.cloud_failures, len(CLOUD_BACKOFF) - 1)
            self.cloud_retry = now + CLOUD_BACKOFF[index] + secrets.randbelow(6)
            self.cloud_failures = min(self.cloud_failures + 1, len(CLOUD_BACKOFF))
            return False
        self.cloud_until = min(now + CLOUD_POSITIVE_TTL, cloud.expires_at)
        self.cloud_retry = self.cloud_failures = 0
        return True

    def logout(self, raw_session: str | None, withdrawal: str | None = None) -> Withdrawal:
        session = digest(raw_session) if raw_session and RANDOM_ID.fullmatch(raw_session) else None
        proof = digest(withdrawal) if withdrawal and RANDOM_ID.fullmatch(withdrawal) else None
        if session is None and proof is None:
            return Withdrawal("no-matching-session")
        with self.lock:
            now = int(self.clock())
            pending = self._pending_for(raw_session, now)
            if pending is not None:
                del self.pending[pending.browser]
                self.flows = {
                    key: flow
                    for key, flow in self.flows.items()
                    if flow.pending_browser != pending.browser
                }
                return Withdrawal("pending-canceled")
            record = self._load()
            verified_withdrawal = (
                proof is not None
                and record.withdrawal_digest is not None
                and record.withdrawal_expires_at > now
                and secrets.compare_digest(proof, record.withdrawal_digest)
            )
            if session not in record.browser_sessions and not verified_withdrawal:
                return Withdrawal("no-matching-session")
            self._save(VaultRecord(owner_id=record.owner_id))
            self.collection_epoch = object()
            self.flows.clear()
            self.pending.clear()
            self.civitai_until = self.civitai_retry = 0
            self.cloud_until = self.cloud_retry = self.cloud_failures = 0
            return Withdrawal("withdrawn", (record.civitai, record.cloud))

    def collection_credential(self, *, require_social: bool = False) -> tuple[int, str] | None:
        """Trusted collection can run after the browser closes, until sign-out or denial."""
        return self._provider_credential(None, "social_write" if require_social else None)

    def active_local_owner(self) -> int | None:
        """Check scheduler ownership without a provider read or a token refresh."""
        with self.lock:
            try:
                record = self._load()
            except VaultError:
                return None
            now = int(self.clock())
            if (
                record.civitai is None
                or record.cloud is None
                or self.civitai_retry > now
                or not any(expiry > now for expiry in record.browser_sessions.values())
            ):
                return None
            return record.owner_id

    def provider_credential(
        self, owner: int, capability: CivitaiPermission
    ) -> tuple[int, str] | None:
        """Return only the current owner's granted credential for an interactive broker."""
        return self._provider_credential(owner, capability)

    def _provider_credential(
        self,
        expected_owner: int | None,
        capability: CivitaiPermission | None,
    ) -> tuple[int, str] | None:
        with self.lock:
            try:
                record = self._load()
                now = int(self.clock())
                owner = record.owner_id
                if owner is None or record.civitai is None or record.cloud is None:
                    return None
                if expected_owner is not None and (
                    owner != expected_owner
                    or not any(expiry > now for expiry in record.browser_sessions.values())
                ):
                    return None
                if self.civitai_retry > now:
                    return None
                record = self._civitai(record, now)
                self._cloud(record, now)
                if record.civitai is not None and (
                    capability is None or record.civitai.permits(capability)
                ):
                    return owner, record.civitai.access
            except IdentityUnavailable:
                self.civitai_retry = int(self.clock()) + 15
            except IdentityDenied:
                self._clear_browser()
            except VaultError:
                return None
            return None

    def community_credential(self, owner: int) -> CloudGrant | None:
        """Only a current browser session for the verified owner can act online."""
        with self.lock:
            try:
                record = self._load()
                now = int(self.clock())
                if (
                    record.owner_id == owner
                    and record.cloud is not None
                    and record.cloud.expires_at > now
                    and self.civitai_until > now
                    and self.cloud_until > now
                    and any(expiry > now for expiry in record.browser_sessions.values())
                ):
                    return record.cloud
            except VaultError:
                pass
            return None

    def revoke(self, credentials: tuple[CivitaiGrant | None, CloudGrant | None]) -> None:
        civitai, cloud = credentials
        if cloud and self.edge is not None:
            self.edge.revoke(cloud)
        if civitai:
            self.provider.revoke(civitai)

    def _clear_browser(self) -> None:
        self.collection_epoch = object()
        try:
            record = self._load()
            self._save(VaultRecord(owner_id=record.owner_id))
        except VaultError:
            return

    def _clear_provider(self) -> None:
        self.collection_epoch = object()
        try:
            record = self._load()
            self._save(
                VaultRecord(owner_id=record.owner_id, username=record.username, cloud=record.cloud)
            )
            self.civitai_until = self.civitai_retry = 0
        except VaultError:
            return

    def _load(self) -> VaultRecord:
        if self.memory_update:
            self.vault.save(self.memory_update)
            self.memory_update = None
        return self.vault.load()

    def _save(self, record: VaultRecord) -> None:
        # A provider can rotate before disk returns. Keep the latest generation in memory,
        # refusing further redemptions until this write is durable.
        self.memory_update = record
        self.vault.save(record)
        self.memory_update = None
