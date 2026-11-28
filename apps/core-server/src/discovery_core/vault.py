"""Credential custody with authenticated encryption and a separate operator-held key."""

import base64
import binascii
import hmac
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import ValidationError

from .identity_models import VaultRecord
from .state import atomic_write

AAD = b"civitai-discovery-vault-v1"
LIMIT = 131072


class VaultError(RuntimeError):
    pass


class Vault:
    def __init__(self, path: Path, key: bytes) -> None:
        if len(key) != 32:
            raise VaultError("Vault key must contain exactly 32 random bytes.")
        self.path = path
        self.cipher = AESGCM(key)
        self._snapshot_key = hmac.digest(key, b"civitai-discovery-archive-proof-v1", "sha256")

    def archive_proof(self, owner: int, name: str, content_digest: str) -> str:
        return hmac.digest(
            self._snapshot_key, f"{owner}:{name}:{content_digest}".encode(), "sha256"
        ).hex()

    @classmethod
    def from_key_file(cls, root: Path, key_path: Path) -> Vault:
        key_path = key_path.resolve()
        if key_path.is_relative_to(root.resolve()):
            raise VaultError(
                "The vault key must be stored separately from the Discovery data directory."
            )
        try:
            if not key_path.is_file() or (os.name != "nt" and key_path.stat().st_mode & 0o077):
                raise VaultError("Protect the vault key so only the server account can read it.")
            with key_path.open("rb") as handle:
                key = handle.read(33)
        except OSError:
            raise VaultError("Could not read the protected vault key.") from None
        return cls(root / "identity.vault", key)

    def load(self) -> VaultRecord:
        try:
            with self.path.open("rb") as handle:
                text = handle.read(LIMIT + 1)
        except FileNotFoundError:
            return VaultRecord()
        except OSError:
            raise VaultError("Protected identity storage is not available.") from None
        try:
            if len(text) > LIMIT:
                raise ValueError("Unexpected vault size.")
            data = base64.b64decode(text.strip(), validate=True)
            if len(data) < 29:
                raise ValueError("Unexpected vault size.")
            return VaultRecord.model_validate_json(self.cipher.decrypt(data[:12], data[12:], AAD))
        except InvalidTag, ValidationError, binascii.Error, ValueError:
            raise VaultError("Protected identity storage could not be verified.") from None

    def save(self, record: VaultRecord) -> None:
        try:
            nonce = secrets.token_bytes(12)
            data = nonce + self.cipher.encrypt(nonce, record.model_dump_json().encode(), AAD)
            atomic_write(self.path, base64.b64encode(data).decode("ascii"))
        except OSError:
            raise VaultError("Protected identity storage could not be updated.") from None
