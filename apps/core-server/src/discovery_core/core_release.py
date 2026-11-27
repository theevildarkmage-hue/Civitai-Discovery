"""Trust contract for core upgrades, independent of module catalogs and install state."""

import base64
import binascii
import re
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

RELEASE_CONTEXT = b"Civitai Discovery 4 core release\0"
MAX_RECEIPT = 48 * 1024
MAX_ASSET_BYTES = 512 * 1024 * 1024
MAX_VALIDITY = 7 * 24 * 60 * 60
CoreChannel = Literal["stable", "preview"]
CorePlatform = Literal["windows-x64", "linux-x64"]
VERSION = re.compile(
    r"(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})"
    r"(?:-(alpha|beta|rc)\.(0|[1-9][0-9]{0,4}))?"
)
PRECEDENCE = {"alpha": 0, "beta": 1, "rc": 2, None: 3}


class CoreReleaseError(ValueError):
    """Safe release validation errors, never raw source or filesystem details."""


def version_key(version: str) -> tuple[int, int, int, int, int]:
    match = VERSION.fullmatch(version)
    if match is None:
        raise CoreReleaseError("invalid-version")
    major, minor, patch, lane, index = match.groups()
    return int(major), int(minor), int(patch), PRECEDENCE[lane], int(index or 0)


class ReleaseModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class CoreAsset(ReleaseModel):
    platform: CorePlatform
    name: Annotated[str, Field(min_length=10, max_length=120)]
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    size: Annotated[int, Field(gt=0, le=MAX_ASSET_BYTES)]


class CoreRelease(ReleaseModel):
    product: Literal["civitai-discovery"]
    version: Annotated[str, Field(max_length=50)]
    channel: CoreChannel
    tag: Annotated[str, Field(max_length=51)]
    source_commit: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
    assets: Annotated[tuple[CoreAsset, ...], Field(min_length=1, max_length=2)]

    @model_validator(mode="after")
    def verify_identity(self) -> CoreRelease:
        stable = version_key(self.version)[3] == PRECEDENCE[None]
        if self.tag != f"v{self.version}" or stable != (self.channel == "stable"):
            raise CoreReleaseError("release-identity")
        if len({a.platform for a in self.assets}) != len(self.assets):
            raise CoreReleaseError("duplicate-platform")
        for asset in self.assets:
            if asset.name != f"{self.product}-{self.version}-{asset.platform}.zip":
                raise CoreReleaseError("asset-identity")
        return self


class CoreReleaseDocument(ReleaseModel):
    schema_version: Annotated[Literal[1], Field(alias="schema")]
    issued_at: Annotated[int, Field(ge=0)]
    expires_at: Annotated[int, Field(ge=0)]
    releases: Annotated[tuple[CoreRelease, ...], Field(max_length=16)]

    @model_validator(mode="after")
    def verify_document(self) -> CoreReleaseDocument:
        if not self.issued_at < self.expires_at <= self.issued_at + MAX_VALIDITY:
            raise CoreReleaseError("release-validity")
        if len({r.version for r in self.releases}) != len(self.releases):
            raise CoreReleaseError("duplicate-release")
        return self


class ReleaseEnvelope(ReleaseModel):
    payload: Annotated[str, Field(max_length=MAX_RECEIPT)]
    signature: Annotated[str, Field(min_length=88, max_length=88)]


def authenticate_release_document(raw: bytes, key: Ed25519PublicKey) -> CoreReleaseDocument:
    if len(raw) > MAX_RECEIPT:
        raise CoreReleaseError("release-size")
    try:
        envelope = ReleaseEnvelope.model_validate_json(raw)
        payload = base64.b64decode(envelope.payload, validate=True)
        signature = base64.b64decode(envelope.signature, validate=True)
        key.verify(signature, RELEASE_CONTEXT + payload)
        return CoreReleaseDocument.model_validate_json(payload)
    except ValidationError, binascii.Error, InvalidSignature:
        raise CoreReleaseError("unverified-release") from None


def verify_release_document(raw: bytes, key: Ed25519PublicKey, now: int) -> CoreReleaseDocument:
    result = authenticate_release_document(raw, key)
    if not result.issued_at <= now < result.expires_at:
        raise CoreReleaseError("release-expired")
    return result


def select_upgrade(
    document: CoreReleaseDocument,
    current: str,
    channel: CoreChannel,
    platform: CorePlatform,
) -> tuple[CoreRelease, CoreAsset] | None:
    key = version_key(current)
    if (key[3] == PRECEDENCE[None]) != (channel == "stable"):
        raise CoreReleaseError("installed-channel-mismatch")
    matches = (
        (release, asset)
        for release in document.releases
        if (channel == "preview" or release.channel == "stable")
        and version_key(release.version) > key
        for asset in release.assets
        if asset.platform == platform
    )
    return max(matches, key=lambda match: version_key(match[0].version), default=None)
