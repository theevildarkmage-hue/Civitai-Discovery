"""Owner-bound, read-only content controls and conservative artwork tag evidence."""

import math
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .archive import LEVELS
from .content_policy import (
    EVIDENCE_TTL,
    ArtworkTags,
    Audience,
    ContentShape,
    ProviderID,
    Rules,
    Switches,
    normalize_artwork_tags,
    normalize_controls,
)
from .content_tag_store import ContentTagStore, TagEntry
from .social_gateway import SocialError, SocialGateway
from .state import atomic_write

MAX_FILE = 16 * 1024 * 1024
MAX_TAGS = 12_000
TAG_PASS_SIZE = 240
TAG_PASS_DELAY = 3.0
TAG_CAMPAIGN_PASSES = 500
MAX_RATING_OWNERS = 4
BatchKind = Literal["import", "tags"]
NextTags = Callable[[set[int]], tuple[int, ...]]


def rule_counts(rules: Rules | None) -> dict[str, int] | None:
    if rules is None:
        return None
    return {
        "creators": len(rules.creators),
        "tags": len(rules.tags),
        "artwork": len(
            rules.images | rules.unknown_images | {image for image, _ in rules.implicit}
        ),
    }


class TagCache(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    owner: ProviderID
    rules: str = Field(pattern=r"^[a-f0-9]{32}$")
    entries: dict[ProviderID, TagEntry] = Field(max_length=MAX_TAGS)


class RatingCache(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    owners: dict[ProviderID, Annotated[dict[ProviderID, int], Field(max_length=MAX_TAGS)]] = Field(
        max_length=MAX_RATING_OWNERS
    )


class ContentMirror:
    def __init__(self, root: Path, gateway: SocialGateway):
        self.rules_path = root / "content-controls.json"
        self.tags_path = root / "content-tags.sqlite"
        self.legacy_tags_path = root / "content-tags.json"
        self.tag_store = ContentTagStore(self.tags_path)
        self.ratings_path = root / "content-verified-ratings.json"
        self.gateway = gateway
        self.lock = threading.Lock()
        self.importing = threading.Lock()
        self.stop = threading.Event()
        self.required = self.rules_path.exists() or self.rules_path.is_symlink()
        self.rules, self.tag_cache = self._read()
        self.rule_counts = rule_counts(self.rules)
        try:
            self.rating_cache: RatingCache | None = RatingCache.model_validate_json(
                self._bytes(self.ratings_path)
            )
        except ValidationError:
            self.rating_cache = None
        self.serial = uuid.uuid4().hex
        self.worker: threading.Thread | None = None
        self.running_for: tuple[int, BatchKind] | None = None
        self.failed_for: int | None = None
        self.retry_at = 0.0
        self.last_kind: BatchKind | None = None
        self.provider_retry_at = 0.0
        self.deferred: dict[int, float] = {}
        self.tags_checked = 0
        self.tag_run_owner: int | None = None
        self.tags_unavailable = self.tags_excluded = 0

    @staticmethod
    def _bytes(path: Path) -> bytes:
        if path.is_symlink():
            return b""
        try:
            with path.open("rb") as file:
                value = file.read(MAX_FILE + 1)
            return value if len(value) <= MAX_FILE else b""
        except OSError:
            return b""

    def _read(self) -> tuple[Rules | None, dict[int, ArtworkTags]]:
        try:
            rules = Rules.model_validate_json(self._bytes(self.rules_path))
        except ValidationError:
            return None, {}
        now = int(time.time())
        try:
            return rules, self.tag_store.read(rules.owner, rules.generation, now)
        except FileNotFoundError:
            pass
        except (OSError, sqlite3.Error, ContentShape) as error:
            # A corrupt optional cache is never accepted as known-empty evidence.
            if self.tag_store.corrupt(error):
                try:
                    self.tag_store.prepare(known_corrupt=True)
                except OSError, sqlite3.Error, ContentShape:
                    pass
            return rules, {}
        try:
            cached = TagCache.model_validate_json(self._bytes(self.legacy_tags_path))
            if (cached.owner, cached.rules) == (rules.owner, rules.generation):
                items = {
                    ident: ArtworkTags(item.ids, item.names, item.observed)
                    for ident, item in cached.entries.items()
                    if 0 <= now - item.observed < EVIDENCE_TTL
                }
                if items:
                    self.tag_store.write(rules.owner, rules.generation, items, now)
                return rules, items
        except OSError, sqlite3.Error, ValueError:
            pass
        return rules, {}

    def audience(
        self,
        owner: int | None,
        switches: Switches,
        ceiling: int,
        *,
        ratings: frozenset[int] | None = None,
    ) -> tuple[Audience, str]:
        with self.lock:
            verified = self.rating_cache
            entries = verified.owners.get(owner, {}) if verified is not None and owner else {}
            observed = (
                frozenset(ident for ident, level in entries.items() if level not in ratings)
                if ratings is not None
                else frozenset()
            )
            rules = self.rules
            if rules is None or rules.owner != owner:
                return Audience(
                    None, switches, exclusions=observed, required=self.required or rules is not None
                ), "unavailable"
            current = Audience.from_rules(
                rules,
                switches,
                ceiling,
                self.tag_cache,
                now=int(time.time()),
                delayed=frozenset(
                    ident for ident, until in self.deferred.items() if until > time.monotonic()
                ),
            )
            return (
                replace(current, exclusions=current.exclusions | observed) if observed else current,
                f"{self.serial}:{int(switches.tags)}{int(switches.accounts)}{int(switches.images)}",
            )

    def accept_rating(self, owner: int, artwork: int, rating: int) -> None:
        """Remember an exact provider classification without expanding old archive eligibility."""
        if rating not in LEVELS.values():
            raise ContentShape("invalid-rating")
        with self.lock:
            verified = self.rating_cache
            owners = dict(verified.owners) if verified is not None else {}
            entries = dict(owners.pop(owner, {}))
            if entries.get(artwork) == rating:
                return
            entries.pop(artwork, None)
            entries[artwork] = rating
            owners[owner] = dict(list(entries.items())[-MAX_TAGS:])
            self.rating_cache = RatingCache(owners=dict(list(owners.items())[-MAX_RATING_OWNERS:]))
            self._write(self.ratings_path, self.rating_cache)

    def status(self, owner: int) -> dict[str, object]:
        with self.lock:
            rules = self.rules if self.rules is not None and self.rules.owner == owner else None
            running = self.running_for
            import_state = (
                ("stale" if time.time() >= rules.imported_at + EVIDENCE_TTL else "current")
                if rules is not None
                else ("unavailable" if self.required or self.rules else "never")
            )
            return {
                "imported": rules is not None,
                "importState": import_state,
                "running": running[1] if running and running[0] == owner else None,
                "tagsChecked": self.tags_checked if running == (owner, "tags") else None,
                "tagsUnavailable": self.tags_unavailable if self.tag_run_owner == owner else None,
                "tagsExcluded": self.tags_excluded if self.tag_run_owner == owner else None,
                "failed": self.failed_for == owner,
                "generation": self.serial if rules is not None else None,
                "counts": self.rule_counts if rules is not None else None,
                "retryIn": max(
                    0,
                    math.ceil(
                        max(
                            self.provider_retry_at,
                            self.retry_at if self.last_kind == "import" else 0,
                        )
                        - time.monotonic()
                    ),
                ),
            }

    def start(
        self,
        owner: int,
        kind: BatchKind,
        allowed: Callable[[], bool],
        ids: Sequence[int] = (),
        next_tags: NextTags | None = None,
    ) -> None:
        with self.lock:
            if (
                self.stop.is_set()
                or self.running_for is not None
                or time.monotonic() < self.provider_retry_at
                or self.last_kind == kind
                and time.monotonic() < self.retry_at
            ):
                return
            self.running_for = (owner, kind)
            self.failed_for = None
            self.tag_run_owner = owner if kind == "tags" else None
            self.tags_unavailable = self.tags_excluded = 0
            self.tags_checked = 0
            self.worker = threading.Thread(
                target=self._refresh,
                args=(owner, kind, allowed, tuple(ids)[:TAG_PASS_SIZE], next_tags),
                daemon=True,
                name="content-control-refresh",
            )
            self.worker.start()

    def _write(self, path: Path, value: BaseModel) -> None:
        data = value.model_dump_json()
        if path.is_symlink() or len(data.encode()) + 1 > MAX_FILE:
            raise ContentShape("snapshot-limit")
        atomic_write(path, data)

    def import_snapshot(
        self,
        owner: int,
        allowed: Callable[[], bool],
        load: Callable[[], object],
    ) -> None:
        """Serialize authoritative reads and commits, including post-action confirmation."""
        if not self.importing.acquire(blocking=False):
            raise ContentShape("content-import-running")
        try:
            if not self._authorized(owner, allowed):
                raise ContentShape("owner-changed")
            raw = load()
            rules = normalize_controls(raw, owner, uuid.uuid4().hex, int(time.time()))
            if not self._authorized(owner, allowed):
                raise ContentShape("owner-changed")
            counts = rule_counts(rules)
            with self.lock:
                self._write(self.rules_path, rules)
                self.rules, self.tag_cache, self.serial = rules, {}, uuid.uuid4().hex
                self.rule_counts = counts
                self.required = True
                self.deferred = {}
        finally:
            self.importing.release()

    def seed_legacy_restrictions(self, rules: Rules, allowed: Callable[[], bool]) -> bool:
        """Retain proven same-account restrictions without claiming a fresh provider mirror."""
        if rules.imported_at != 0 or not self.importing.acquire(blocking=False):
            raise ContentShape("content-import-running")
        try:
            if not allowed():
                raise ContentShape("owner-changed")
            with self.lock:
                # An already verified mirror (including another owner's) is never displaced.
                if (
                    self.required
                    or self.rules is not None
                    or not (
                        rules.creators or rules.creator_names or rules.tags or rules.unknown_images
                    )
                ):
                    return False
                self._write(self.rules_path, rules)
                self.rules, self.tag_cache, self.serial = rules, {}, uuid.uuid4().hex
                self.rule_counts = rule_counts(rules)
                self.required = True
                return True
        finally:
            self.importing.release()

    def _refresh(
        self,
        owner: int,
        kind: BatchKind,
        allowed: Callable[[], bool],
        ids: tuple[int, ...],
        next_tags: NextTags | None,
    ) -> None:
        delay = TAG_PASS_DELAY
        try:
            deadline = time.monotonic() + 90
            if self.stop.is_set() or not allowed():
                raise ContentShape("owner-changed")
            if kind == "import":
                self.import_snapshot(
                    owner,
                    allowed,
                    lambda: self.gateway.content_controls(owner, self.stop, deadline, allowed),
                )
            else:
                with self.lock:
                    rules = self.rules
                    if rules is None or rules.owner != owner:
                        raise ContentShape("controls-unavailable")
                    if self.tag_store.prepare():
                        self.tag_cache = {}
                        self.serial = uuid.uuid4().hex
                self._check_tags(owner, rules.generation, allowed, ids, next_tags)
        except (SocialError, ContentShape, ValidationError, OSError, sqlite3.Error) as error:
            if isinstance(error, SocialError):
                delay = max(delay, error.retry)
            with self.lock:
                self.failed_for = owner
                if isinstance(error, SocialError):
                    self.provider_retry_at = time.monotonic() + delay
        finally:
            with self.lock:
                self.running_for = None
                self.retry_at = time.monotonic() + delay
                self.last_kind = kind

    def _check_tags(
        self,
        owner: int,
        generation: str,
        allowed: Callable[[], bool],
        ids: tuple[int, ...],
        next_tags: NextTags | None,
    ) -> None:
        attempted: set[int] = set()
        had_missing = False
        for _ in range(TAG_CAMPAIGN_PASSES):
            deadline = time.monotonic() + 90
            fresh: dict[int, ArtworkTags] = {}
            missing = []
            for offset in range(0, len(ids), 12):
                batch = ids[offset : offset + 12]
                observed = self.gateway.trait_batch(
                    "tag.getVotableTags", batch, owner, self.stop, deadline, allowed
                )
                for ident, raw in zip(batch, observed, strict=True):
                    if (known := normalize_artwork_tags(raw)) is not None:
                        fresh[ident] = known
                    else:
                        missing.append(ident)
            if not self._authorized(owner, allowed):
                raise ContentShape("owner-changed")
            if fresh:
                self.accept_tags(owner, generation, fresh)
            with self.lock:
                now = time.monotonic()
                retained = {ident: until for ident, until in self.deferred.items() if until > now}
                self.deferred = dict(
                    list({**retained, **dict.fromkeys(missing, now + 300)}.items())[-MAX_TAGS:]
                )
                self.tags_checked += len(fresh)
                if self.rules is not None and (self.rules.owner, self.rules.generation) == (
                    owner,
                    generation,
                ):
                    self.tags_unavailable += len(missing)
                    self.tags_excluded += sum(
                        not value.ids.isdisjoint(self.rules.tags)
                        or not value.names.isdisjoint(self.rules.tag_names)
                        for value in fresh.values()
                    )
            attempted.update(ids)
            had_missing = had_missing or bool(missing)
            if next_tags is None or self.stop.is_set():
                break
            if not allowed():
                raise ContentShape("owner-changed")
            ids = next_tags(attempted)[:TAG_PASS_SIZE]
            if not ids or self.stop.wait(TAG_PASS_DELAY):
                break
        else:
            raise ContentShape("tag-check-budget")
        if had_missing:
            raise ContentShape("tag-check-incomplete")

    def accept_tags(
        self,
        owner: int,
        generation: str,
        fresh: dict[int, ArtworkTags],
    ) -> None:
        if not fresh or len(fresh) > 240:
            return
        with self.lock:
            if self.rules is None or (self.rules.owner, self.rules.generation) != (
                owner,
                generation,
            ):
                raise ContentShape("rules-changed")
            now = int(time.time())
            updates = {ident: replace(value, observed=now) for ident, value in fresh.items()}
            try:
                self.tag_store.write(owner, generation, updates, now)
            except (sqlite3.Error, ContentShape) as error:
                if not self.tag_store.corrupt(error):
                    raise
                self.tag_cache = {}
                self.serial = uuid.uuid4().hex
                self.tag_store.prepare(known_corrupt=True)
                self.tag_store.write(owner, generation, updates, now)
            # Existing Audience objects retain their exact evidence snapshot.
            self.tag_cache = {
                ident: item
                for ident, item in self.tag_cache.items()
                if item.observed is not None and 0 <= now - item.observed < EVIDENCE_TTL
            } | updates
            self.serial = uuid.uuid4().hex

    def _authorized(self, owner: int, allowed: Callable[[], bool]) -> bool:
        if self.stop.is_set() or not allowed():
            return False
        credentials = self.gateway.credential()
        return credentials is not None and credentials[0] == owner

    @contextmanager
    def lifecycle(self) -> Iterator[None]:
        try:
            yield
        finally:
            with self.lock:
                self.stop.set()
                worker = self.worker
            if worker is not None:
                worker.join(timeout=8)
