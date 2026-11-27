"""Read the normalized, authorized portions of a v3 profile cache."""

import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .content_mirror import ContentMirror
from .content_policy import Rules
from .follower_counts import MAX_SCOPE, FollowerCounts
from .legacy_archive_source import LegacySourceError, _table_columns, open_legacy
from .legacy_seen import _owner


@dataclass(frozen=True)
class LegacyCaches:
    fingerprint: str
    followers: tuple[tuple[int, int, float], ...]
    restrictions: Rules | None
    taste_rebuild: bool
    following_rebuild: bool

    def projection(self) -> dict[str, object]:
        rules = self.restrictions
        return {
            "followerCounts": len(self.followers),
            "hiddenCreators": len(rules.creators) if rules else 0,
            "hiddenArtwork": len(rules.unknown_images) if rules else 0,
            "hiddenTags": len(rules.tags) if rules else 0,
            "rebuildTaste": self.taste_rebuild,
            "rebuildFollows": self.following_rebuild,
        }


def identifier(value: object, *, zero: bool = False) -> int | None:
    if type(value) is int and (0 if zero else 1) <= value <= 2**53 - 1:
        return value
    return None


def _cache_rows(db: sqlite3.Connection, query: str) -> list[sqlite3.Row]:
    rows = db.execute(query, (MAX_SCOPE + 1,)).fetchall()
    if len(rows) > MAX_SCOPE:
        raise LegacySourceError("The v3 cache exceeds the safe transfer limit.")
    return rows


def _old_date(value: object) -> float | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except ValueError, OverflowError, OSError:
        return None


def _labels(rows: list[sqlite3.Row]) -> tuple[frozenset[int], frozenset[str]]:
    ids: set[int] = set()
    names: set[str] = set()
    for ident, label in rows:
        parsed = identifier(ident)
        if parsed is not None:
            ids.add(parsed)
            if (
                isinstance(label, str)
                and 0 < len(label) <= 200
                and label.isprintable()
                and label.strip()
            ):
                names.add(label.strip().casefold())
    return frozenset(ids), frozenset(names)


def preview_caches(source: Path, owner: int) -> LegacyCaches:
    with open_legacy(source) as (db, fingerprint):
        _owner(db, owner)
        followers: tuple[tuple[int, int, float], ...] = ()
        if {"creator_id", "follower_count", "fetched_at"}.issubset(
            _table_columns(db, "creator_followers")
        ):
            followers = tuple(
                (ident, count, stamp)
                for raw_id, raw_count, raw_stamp in _cache_rows(
                    db, "SELECT creator_id,follower_count,fetched_at FROM creator_followers LIMIT ?"
                )
                if (ident := identifier(raw_id)) is not None
                and (count := identifier(raw_count, zero=True)) is not None
                and (stamp := _old_date(raw_stamp)) is not None
            )
        rules = None
        stamp = db.execute(
            "SELECT value FROM sync_state WHERE key='hidden_imported_at' LIMIT 1"
        ).fetchone()
        if (
            stamp is not None
            and _old_date(stamp[0]) is not None
            and {"creator_id", "username_key"}.issubset(_table_columns(db, "hidden_creators"))
            and {"tag_id", "tag_name"}.issubset(_table_columns(db, "hidden_tags"))
            and "image_id" in _table_columns(db, "hidden_images")
        ):
            creators, names = _labels(
                _cache_rows(db, "SELECT creator_id,username_key FROM hidden_creators LIMIT ?")
            )
            tags, labels = _labels(
                _cache_rows(db, "SELECT tag_id,tag_name FROM hidden_tags LIMIT ?")
            )
            images = frozenset(
                value
                for (ident,) in _cache_rows(db, "SELECT image_id FROM hidden_images LIMIT ?")
                if (value := identifier(ident)) is not None
            )
            rules = Rules(
                owner=owner,
                generation=uuid.uuid4().hex,
                imported_at=0,
                creators=creators,
                creator_names=names,
                unnamed_creator=len(names) < len(creators),
                images=frozenset(),
                unknown_images=images,
                implicit=frozenset(),
                tags=tags,
                tag_names=labels,
                known_tags=frozenset(),
                rating_tags=frozenset(),
            )
        return LegacyCaches(
            fingerprint,
            followers,
            rules,
            bool(_table_columns(db, "reacted_images")),
            bool(_table_columns(db, "followed_creators")),
        )


class CacheCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["preview", "followers", "restrictions"]
    ticket: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None


@dataclass(frozen=True)
class CacheProof:
    owner: int
    fingerprint: str
    ticket: str
    expires: float


class LegacyCacheTransfer:
    def __init__(self, profile: Path, followers: FollowerCounts, content: ContentMirror) -> None:
        self.profile = profile
        self.followers = followers
        self.content = content
        self.lock = threading.Lock()
        self.proof: CacheProof | None = None

    def execute(
        self, owner: int, command: CacheCommand, authorized: Callable[[], bool]
    ) -> dict[str, object]:
        with self.lock:
            if not authorized():
                raise LegacySourceError("The profile cache transfer is no longer authorized.")
            if command.action == "preview" and command.ticket is None:
                plan = preview_caches(self.profile / "taste.sqlite3", owner)
                if not authorized():
                    raise LegacySourceError("The profile cache transfer is no longer authorized.")
                self.proof = CacheProof(
                    owner, plan.fingerprint, secrets.token_hex(16), time.monotonic() + 600
                )
                return {
                    "phase": "preview",
                    "ticket": self.proof.ticket,
                    "counts": plan.projection(),
                    "rebuildTimeMachine": (self.profile / "timemachine.sqlite3").is_file(),
                }
            proof = self.proof
            if (
                command.action == "preview"
                or proof is None
                or proof.owner != owner
                or proof.expires <= time.monotonic()
                or command.ticket is None
                or not secrets.compare_digest(command.ticket, proof.ticket)
            ):
                raise LegacySourceError("Preview the v3 cache again before importing.")
            plan = preview_caches(self.profile / "taste.sqlite3", owner)
            if plan.fingerprint != proof.fingerprint or not authorized():
                raise LegacySourceError("The v3 cache changed. Preview it again before importing.")
            if command.action == "followers":
                written = self.followers.merge_legacy_counts(owner, plan.followers, authorized)
                return {"phase": "complete", "importedFollowers": written}
            retained = bool(
                plan.restrictions
                and self.content.seed_legacy_restrictions(plan.restrictions, authorized)
            )
            return {"phase": "complete", "installedRestrictions": retained}
