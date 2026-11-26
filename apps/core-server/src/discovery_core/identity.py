"""Single-account browser sessions and coordinated provider renewal."""

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from .identity_models import CivitaiGrant, CloudGrant, VaultRecord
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
SESSION_TTL = 8 * 3600
CIVITAI_POSITIVE_TTL = 60
CLOUD_POSITIVE_TTL = 900
CLOUD_BACKOFF = (30, 60, 120, 300, 900)


@dataclass(frozen=True)
class PendingFlow:
    state: str = field(repr=False)
    browser: str = field(repr=False)
    verifier: str = field(repr=False)
    challenge: Challenge = field(repr=False)
    expires_at: int


@dataclass(frozen=True)
class SessionState:
    authenticated: bool = False
    cloud: Literal["online", "unavailable", "signed-out"] = "signed-out"
    blocked: Literal["", "civitai-unavailable", "verification-required"] = ""
    owner_id: int | None = field(default=None, repr=False)
    owner_name: str | None = field(default=None, repr=False)
    social_write: bool = False


class Identity:
    def __init__(
        self,
        provider: Civitai,
        edge: DiscoveryEdge,
        vault: Vault,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.provider = provider
        self.edge = edge
        self.vault = vault
        self.clock = clock
        self.lock = threading.Lock()
        self.flow: PendingFlow | None = None
        self.flow_limit = 0
        self.memory_update: VaultRecord | None = None
        self.civitai_until = 0
        self.civitai_retry = 0
        self.cloud_until = 0
        self.cloud_retry = 0
        self.cloud_failures = 0

    def begin(self) -> tuple[str, str]:
        with self.lock:
            now = int(self.clock())
            if self.flow is not None and self.flow.expires_at > now:
                raise IdentityDenied("A sign-in is already in progress.")
            if self.flow_limit > now:
                raise IdentityUnavailable("Please wait before trying sign-in again.")
            self.flow_limit = now + 3
            challenge = self.edge.challenge()
            flow = PendingFlow(
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(64),
                challenge,
                min(now + FLOW_TTL, challenge.expires_at),
            )
            self.flow = flow
            return self.provider.authorization_url(
                flow.state, flow.verifier, challenge.nonce
            ), flow.browser

    def complete(
        self, browser: str | None, state: str, code: str | None, *, canceled: bool = False
    ) -> str:
        with self.lock:
            flow = self.flow
            if (
                not flow
                or not browser
                or RANDOM_ID.fullmatch(browser) is None
                or RANDOM_ID.fullmatch(state) is None
                or not secrets.compare_digest(state, flow.state)
                or not secrets.compare_digest(browser, flow.browser)
                or flow.expires_at <= self.clock()
            ):
                raise IdentityDenied("Sign-in did not match the initiating browser.")
            self.flow = None
            if canceled or not code:
                raise IdentityDenied("Sign-in was canceled.")
            prior = self._load()
            grant, assertion = self.provider.redeem(code, flow.verifier)
            try:
                member, username = self.provider.profile(grant)
                if prior.owner_id is not None and prior.owner_id != member:
                    raise IdentityDenied("This installation belongs to another Civitai account.")
                cloud = self.edge.enroll(assertion, flow.challenge, member)
            except IdentityDenied, IdentityUnavailable:
                self.provider.revoke(grant)
                raise
            now = int(self.clock())
            session = secrets.token_urlsafe(32)
            self._save(
                VaultRecord(
                    owner_id=member,
                    username=username,
                    civitai=grant,
                    cloud=cloud,
                    browser_sessions={digest(session): now + SESSION_TTL},
                )
            )
            self.civitai_until = min(now + CIVITAI_POSITIVE_TTL, grant.expires_at)
            self.cloud_until = min(now + CLOUD_POSITIVE_TTL, cloud.expires_at)
            self.civitai_retry = self.cloud_retry = self.cloud_failures = 0
            return session

    def status(self, raw_session: str | None) -> SessionState:
        if raw_session is None or RANDOM_ID.fullmatch(raw_session) is None:
            return SessionState()
        with self.lock:
            try:
                record = self._load()
                now = int(self.clock())
                if (
                    record.browser_sessions.get(digest(raw_session), 0) <= now
                    or record.owner_id is None
                    or record.civitai is None
                    or record.cloud is None
                ):
                    return SessionState()
                if self.civitai_retry > now:
                    return SessionState(blocked="civitai-unavailable")
                record = self._civitai(record, now)
            except IdentityUnavailable:
                self.civitai_retry = int(self.clock()) + 15
                return SessionState(blocked="civitai-unavailable")
            except VaultError:
                return SessionState(blocked="civitai-unavailable")
            except IdentityDenied:
                self._clear_browser()
                return SessionState(blocked="verification-required")
            try:
                cloud_ok = self._cloud(record, now)
            except IdentityDenied:
                self._clear_browser()
                return SessionState(blocked="verification-required")
            except VaultError:
                return SessionState(blocked="verification-required")
            return SessionState(
                True,
                "online" if cloud_ok else "unavailable",
                owner_id=record.owner_id,
                owner_name=record.username,
                social_write=bool(record.civitai and record.civitai.social_write),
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

    def logout(self, raw_session: str | None) -> tuple[CivitaiGrant | None, CloudGrant | None]:
        if raw_session is None or RANDOM_ID.fullmatch(raw_session) is None:
            return None, None
        with self.lock:
            record = self._load()
            if record.browser_sessions.get(digest(raw_session), 0) <= self.clock():
                return None, None
            self._save(VaultRecord(owner_id=record.owner_id))
            self.flow = None
            self.civitai_until = self.civitai_retry = 0
            self.cloud_until = self.cloud_retry = self.cloud_failures = 0
            return record.civitai, record.cloud

    def collection_credential(self, *, require_social: bool = False) -> tuple[int, str] | None:
        """Trusted collection can run after the browser closes, until sign-out or denial."""
        with self.lock:
            try:
                record = self._load()
                now = int(self.clock())
                owner = record.owner_id
                if owner is None or record.civitai is None or record.cloud is None:
                    return None
                if self.civitai_retry > now:
                    return None
                record = self._civitai(record, now)
                self._cloud(record, now)
                if record.civitai is not None and (
                    record.civitai.social_write or not require_social
                ):
                    return owner, record.civitai.access
            except IdentityUnavailable:
                self.civitai_retry = int(self.clock()) + 15
            except IdentityDenied:
                self._clear_browser()
            except VaultError:
                return None
            return None

    def revoke(self, credentials: tuple[CivitaiGrant | None, CloudGrant | None]) -> None:
        civitai, cloud = credentials
        if cloud:
            self.edge.revoke(cloud)
        if civitai:
            self.provider.revoke(civitai)

    def _clear_browser(self) -> None:
        try:
            record = self._load()
            self._save(VaultRecord(owner_id=record.owner_id))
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
