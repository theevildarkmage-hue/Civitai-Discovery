"""Typed custody model for the one supported Civitai account."""

from pydantic import BaseModel, ConfigDict, Field


class IdentityRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class CivitaiGrant(IdentityRecord):
    access: str = Field(min_length=1, max_length=8192, repr=False)
    refresh: str | None = Field(min_length=1, max_length=8192, repr=False)
    expires_at: int
    social_write: bool = False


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
