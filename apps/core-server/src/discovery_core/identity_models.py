"""Typed custody model for the one supported Civitai account."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CivitaiPermission = Literal["social_write", "user_write", "collections_read", "collections_write"]


class IdentityRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class CivitaiGrant(IdentityRecord):
    access: str = Field(min_length=1, max_length=8192, repr=False)
    refresh: str | None = Field(min_length=1, max_length=8192, repr=False)
    expires_at: int
    social_write: bool = False
    user_write: bool = False
    collections_read: bool = False
    collections_write: bool = False

    def permits(self, capability: CivitaiPermission) -> bool:
        if capability == "social_write":
            return self.social_write
        if capability == "user_write":
            return self.user_write
        if capability == "collections_read":
            return self.collections_read
        return capability == "collections_write" and self.collections_write


class Renewal(IdentityRecord):
    credential: str = Field(repr=False)
    expires_at: int
    absolute_expires_at: int
    device_key: str = Field(repr=False)
    pending_request: str | None = Field(default=None, repr=False)


class CloudGrant(IdentityRecord):
    session: str = Field(repr=False)
    expires_at: int
    renewal: Renewal


class VaultRecord(IdentityRecord):
    owner_id: int | None = Field(default=None, gt=0)
    username: str | None = None
    civitai: CivitaiGrant | None = Field(default=None, repr=False)
    cloud: CloudGrant | None = Field(default=None, repr=False)
    browser_sessions: dict[str, int] = Field(default_factory=dict, repr=False)
    withdrawal_digest: str | None = Field(default=None, repr=False)
    withdrawal_expires_at: int = Field(default=0, ge=0)
