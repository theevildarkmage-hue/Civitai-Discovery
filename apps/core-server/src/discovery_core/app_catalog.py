"""Offline verification of owner-signed review and revocation receipts."""

import base64
import binascii
import threading
import time
from pathlib import Path
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, ValidationError, model_validator

from .module_contracts import AppId, ShortText, Spec
from .package_format import PackageError, approved_release
from .state import atomic_write

CAP = 128 * 1024
SHA = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class CatalogEntry(Spec):
    app: AppId
    name: ShortText
    version: Annotated[str, Field(pattern=r"^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$")]
    url: Annotated[str, Field(max_length=512)]
    sha256: SHA


class CatalogDocument(Spec):
    version: Literal[1]
    issued_at: Annotated[int, Field(ge=0)]
    expires_at: Annotated[int, Field(ge=0)]
    releases: tuple[CatalogEntry, ...] = Field(max_length=64)
    revoked: tuple[SHA, ...] = Field(default=(), max_length=512)
    withdrawn: tuple[SHA, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def verify_structure(self) -> CatalogDocument:
        if not self.issued_at < self.expires_at <= self.issued_at + 7 * 86400:
            raise ValueError("Catalog validity interval is outside its limit.")
        if len({entry.app for entry in self.releases}) != len(self.releases):
            raise ValueError("Catalog app identities must be unique.")
        if any(not approved_release(entry.url) for entry in self.releases):
            raise ValueError("Catalog package source is not approved.")
        return self


class Envelope(Spec):
    payload: Annotated[str, Field(max_length=CAP)]
    signature: Annotated[str, Field(max_length=88)]


class AppCatalog:
    def __init__(self, source: Path | None, receipt: Path, public_key: bytes) -> None:
        self.source = source
        self.receipt = receipt
        self.key = Ed25519PublicKey.from_public_bytes(public_key)
        self.lock = threading.RLock()
        self.scanned = -100.0
        self.latest = self._read(receipt)
        self.unpersisted_revocations: frozenset[str] = frozenset()
        self.scan()

    def _read(self, path: Path) -> tuple[CatalogDocument, str] | None:
        if path.is_symlink():
            return None
        try:
            with path.open("rb") as handle:
                raw = handle.read(CAP + 1)
            return self._verify(raw)
        except OSError:
            return None

    def _verify(self, raw: bytes) -> tuple[CatalogDocument, str] | None:
        if len(raw) > CAP:
            return None
        try:
            envelope = Envelope.model_validate_json(raw)
            data = base64.b64decode(envelope.payload, validate=True)
            signature = base64.b64decode(envelope.signature, validate=True)
            self.key.verify(signature, data)
            parsed = CatalogDocument.model_validate_json(data)
            if parsed.issued_at > time.time() + 60:
                return None
            return parsed, raw.decode("utf-8")
        except OSError, UnicodeError, InvalidSignature, binascii.Error, ValidationError:
            return None

    def _set(self, current: tuple[CatalogDocument, str]) -> bool:
        if not set(current[0].revoked).issuperset(self.unpersisted_revocations):
            return False
        if self.latest is not None:
            if current[0] == self.latest[0]:
                return True
            if current[0].issued_at <= self.latest[0].issued_at or not set(
                current[0].revoked
            ).issuperset(self.latest[0].revoked):
                return False
        try:
            atomic_write(self.receipt, current[1])
        except OSError:
            self.unpersisted_revocations |= frozenset(current[0].revoked)
            return False
        self.latest = current
        self.unpersisted_revocations = frozenset()
        return True

    def security_revocations(self) -> frozenset[str]:
        with self.lock:
            current = self.scan()
            return frozenset(current.revoked if current else ()) | self.unpersisted_revocations

    def accept(self, raw: bytes) -> bool:
        current = self._verify(raw)
        with self.lock:
            return current is not None and self._set(current)

    def scan(self) -> CatalogDocument | None:
        with self.lock:
            if time.monotonic() >= self.scanned + 3:
                self.scanned = time.monotonic()
                current = self._read(self.source) if self.source is not None else None
                if current is not None:
                    self._set(current)
            return self.latest[0] if self.latest else None

    def listing(self) -> dict[str, object]:
        current = self.scan()
        if current is None or current.expires_at <= time.time():
            return {"available": False, "releases": []}
        blocked = self.security_revocations() | set(current.withdrawn)
        return {
            "available": True,
            "releases": [
                row.model_dump(mode="json") for row in current.releases if row.sha256 not in blocked
            ],
        }

    def release(self, app: str) -> CatalogEntry:
        current = self.scan()
        if current and current.expires_at > time.time():
            blocked = self.security_revocations() | set(current.withdrawn)
            for row in current.releases:
                if row.app == app and row.sha256 not in blocked:
                    return row
        raise PackageError("That reviewed release is unavailable.")

    def release_proof(self, app: str, version: str, digest: str) -> str:
        with self.lock:
            release = self.release(app)
            if release.version == version and release.sha256 == digest and self.latest:
                return self.latest[1]
        raise PackageError("That reviewed release is unavailable.")

    def recognizes_provenance(self, raw: bytes, app: str, version: str, digest: str) -> bool:
        record = self._verify(raw)
        return record is not None and any(
            (row.app, row.version, row.sha256) == (app, version, digest)
            for row in record[0].releases
        )
