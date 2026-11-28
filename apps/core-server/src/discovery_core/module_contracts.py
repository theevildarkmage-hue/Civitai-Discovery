"""Version 1 data-only package contract. No arbitrary assets or executable fields."""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AppId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{2,39}$")]
Capability = Annotated[str, Field(pattern=r"^[a-z][a-z0-9.-]{2,49}$")]
ShortText = Annotated[str, Field(min_length=1, max_length=80)]
Description = Annotated[str, Field(min_length=1, max_length=400)]
MAX_MODULE_PERMISSIONS = 15
OFFICIAL_MANIFESTS = {
    "community": "ef4bdf0c018b951e2f07d9faebb43a5549944e62c81074c7df838cd9ea5f3eac",
    "daily-gallery": "ac055a11beaf7a5b8e3285f9f28c683ee06e735ed40b0f30ad08baeb20c1b98a",
    "field-notes": "f0dca07abe4440781cbd5d7af8c7a79cb50d129f2012e6db8ba7bd6382845465",
    "my-profile": "6d2c861cda2614dbad3859e8dfd1ed26413d529af422b27718d74ae2553930b1",
    "time-machine": "f4db00b931cef1ae067c8841a0eeda9007734cd9998d91f079effe13d0f53eaa",
}
Permission = Literal[
    "archive.read",
    "archive.gallery",
    "archive.build",
    "gallery.personal",
    "gallery.recommend",
    "gallery.actions",
    "artwork.collections",
    "artwork.hide-creator",
    "artwork.reactions.read",
    "artwork.reactions.write",
    "artwork.follow.read",
    "artwork.follow.write",
    "gallery.history",
    "history.walk",
    "profile.insights",
    "community.read",
    "community.contribute",
    "archive.media",
    "events.publish",
    "events.subscribe",
    "settings.write",
    "jobs.summary",
]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class TextBlock(Spec):
    kind: Literal["text"]
    title: ShortText
    body: Description


class ArchiveBlock(Spec):
    kind: Literal["archive"]
    title: ShortText
    maximum: Literal[4, 8, 12] = 4
    media: bool = False


PersonalView = Literal["followed", "new", "for-you", "emerging"]


class GalleryBlock(Spec):
    kind: Literal["gallery"]
    title: ShortText
    media: bool = False
    personal_views: tuple[PersonalView, ...] = Field(default=(), max_length=4)
    social_actions: bool = False
    collection_actions: bool = False
    hide_artist: bool = False
    seen_tracking: bool = False
    build: bool = False


class HistoryBlock(Spec):
    kind: Literal["history"]
    title: ShortText
    media: bool = False
    social_actions: bool = False
    collection_actions: bool = False
    hide_artist: bool = False


class ProfileBlock(Spec):
    kind: Literal["profile"]
    title: ShortText
    social_actions: bool = False


class CommunityBlock(Spec):
    kind: Literal["community"]
    title: ShortText
    media: bool = False
    contribute: bool = False
    collection_actions: bool = False
    hide_artist: bool = False
    reaction_state: bool = False
    reaction_writes: bool = False
    follow_state: bool = False
    follow_writes: bool = False


class LinkBlock(Spec):
    kind: Literal["capability"]
    title: ShortText
    target: Capability


class EventBlock(Spec):
    kind: Literal["event"]
    title: ShortText
    topic: Capability


Block = Annotated[
    TextBlock
    | ArchiveBlock
    | GalleryBlock
    | HistoryBlock
    | ProfileBlock
    | CommunityBlock
    | LinkBlock
    | EventBlock,
    Field(discriminator="kind"),
]


class SummaryJob(Spec):
    operation: Literal["archive.summary"]
    every_hours: Literal[12, 24]


class ModulePackage(Spec):
    sdk: Literal[1]
    id: AppId
    name: ShortText
    version: Annotated[str, Field(pattern=r"^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$")]
    summary: Description
    theme: Literal["mint", "amber", "violet"] = "mint"
    permissions: tuple[Permission, ...] = Field(default=(), max_length=MAX_MODULE_PERMISSIONS)
    capabilities: tuple[Capability, ...] = Field(default=(), max_length=8)
    subscriptions: tuple[Capability, ...] = Field(default=(), max_length=8)
    screen: tuple[Block, ...] = Field(min_length=1, max_length=12)
    job: SummaryJob | None = None

    @model_validator(mode="after")
    def validate_capabilities(self) -> ModulePackage:
        if self.id in {"core", "system", "settings", "storage", "diagnostics"}:
            raise ValueError("Core application identifiers are reserved.")
        if len(set(self.permissions)) != len(self.permissions):
            raise ValueError("Duplicate permissions.")
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("Duplicate capabilities.")
        if self.subscriptions and "events.subscribe" not in self.permissions:
            raise ValueError("Subscriptions require event subscription permission.")
        if self.job is not None and not {"archive.read", "jobs.summary"}.issubset(self.permissions):
            raise ValueError("Summary jobs require archive and job permission.")
        for block in self.screen:
            if block.kind == "archive" and "archive.read" not in self.permissions:
                raise ValueError("Archive blocks require archive permission.")
            if block.kind == "gallery" and "archive.gallery" not in self.permissions:
                raise ValueError("Gallery blocks require gallery permission.")
            if block.kind == "gallery" and block.build and "archive.build" not in self.permissions:
                raise ValueError("Building archive periods requires separate permission.")
            if (
                block.kind == "gallery"
                and block.personal_views
                and (
                    "gallery.personal" not in self.permissions
                    or len(set(block.personal_views)) != len(block.personal_views)
                )
            ):
                raise ValueError("Personal views require separate gallery permission.")
            if (
                block.kind == "gallery"
                and any(view in ("for-you", "emerging") for view in block.personal_views)
                and "gallery.recommend" not in self.permissions
            ):
                raise ValueError("Recommendation views require separate recommendation permission.")
            if (
                block.kind in ("gallery", "history", "profile")
                and block.social_actions
                and "gallery.actions" not in self.permissions
            ):
                raise ValueError("Gallery actions require separate write permission.")
            if (
                block.kind in ("gallery", "history", "community")
                and block.collection_actions
                and "artwork.collections" not in self.permissions
            ):
                raise ValueError("Artwork collections require explicit permission.")
            if (
                block.kind in ("gallery", "history", "community")
                and block.hide_artist
                and "artwork.hide-creator" not in self.permissions
            ):
                raise ValueError("Hiding artists requires explicit permission.")
            if (
                block.kind == "community"
                and block.reaction_state
                and "artwork.reactions.read" not in self.permissions
            ):
                raise ValueError("Reaction state requires explicit read permission.")
            if (
                block.kind == "community"
                and block.reaction_writes
                and (not block.reaction_state or "artwork.reactions.write" not in self.permissions)
            ):
                raise ValueError("Reaction controls require explicit read and write permission.")
            if (
                block.kind == "community"
                and block.follow_state
                and "artwork.follow.read" not in self.permissions
            ):
                raise ValueError("Following state requires explicit read permission.")
            if (
                block.kind == "community"
                and block.follow_writes
                and (not block.follow_state or "artwork.follow.write" not in self.permissions)
            ):
                raise ValueError("Follow controls require explicit read and write permission.")
            if (
                block.kind == "gallery"
                and block.seen_tracking
                and "gallery.history" not in self.permissions
            ):
                raise ValueError("Gallery history requires separate permission.")
            if block.kind == "history" and not {"history.walk", "gallery.personal"}.issubset(
                self.permissions
            ):
                raise ValueError("Time Machine requires history and personal read permission.")
            if block.kind == "profile" and not {"profile.insights", "gallery.personal"}.issubset(
                self.permissions
            ):
                raise ValueError("Profile requires profile and personal read permission.")
            if block.kind == "community" and (
                "community.read" not in self.permissions
                or block.contribute
                and "community.contribute" not in self.permissions
            ):
                raise ValueError(
                    "Community requires read permission and separate contribution permission."
                )
            if (
                block.kind in ("archive", "gallery", "history", "community")
                and block.media
                and "archive.media" not in self.permissions
            ):
                raise ValueError("Media-enabled blocks require media permission.")
            if block.kind == "event" and "events.publish" not in self.permissions:
                raise ValueError("Event blocks require event permission.")
        return self


def manifest_digest(spec: ModulePackage) -> str:
    data = spec.model_dump(mode="json")
    for key in ("permissions", "subscriptions", "capabilities"):
        data[key] = sorted(data[key])
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def official_manifest(spec: ModulePackage) -> bool:
    expected = OFFICIAL_MANIFESTS.get(spec.id)
    return expected is not None and manifest_digest(spec) == expected


class ModuleCommand(Spec):
    op: Literal["enable", "disable", "settings", "publish"]
    app: AppId
    permissions: tuple[Permission, ...] = Field(default=(), max_length=MAX_MODULE_PERMISSIONS)
    compact: bool | None = None
    topic: Capability | None = None


class ModulePreferences(Spec):
    compact: bool = False
