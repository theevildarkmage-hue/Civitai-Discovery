"""Registry and broker for typed, non-executable extension packages."""

import hashlib
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from .archive import LEVELS, Archive, ArchiveError
from .archive_duplicates import DuplicateReport, duplicate_report
from .archive_gallery import (
    ArchiveGallery,
    GalleryMediaType,
    GalleryNavigation,
    GalleryOrder,
    GalleryWindow,
)
from .archive_observations import inspect_observation, store_observations, targets_for
from .artist_hiding import ArtistGrantRequired, ArtistHiding
from .artwork_collections import ArtworkCollections, CollectionGrantRequired
from .artwork_facts import ArtworkDetailService, ArtworkFacts, FactsFiltered, FactsUnavailable
from .card_metadata import CardMetadata, CardTarget
from .community import Community, CommunityCommand, CommunityScope, NoticeMedia
from .community_wire import CommunityError
from .content_mirror import ContentMirror
from .content_policy import Audience, ContentShape, Switches
from .gallery_actions import ActionCommand, GalleryActions, Target
from .gallery_build import BuildScope
from .gallery_build_plan import BuildSelection
from .gallery_calendar import gallery_calendar
from .gallery_paging import GalleryPageExpired, GalleryPaging, PagingScope
from .gallery_seen import MAX_MARK, SeenStore
from .identity import SessionState
from .media_availability import MissingArtwork
from .module_contracts import (
    ModuleCommand,
    ModulePackage,
    ModulePreferences,
    PersonalView,
    official_manifest,
)
from .module_jobs import JobLedger
from .profile_features import ProfileFeatures
from .profile_summary import (
    WORTH_FOLLOWING,
    gallery_reaction_badges,
    profile_summary,
    worth_overview,
)
from .recommendations import PlanView, RecommendationOutdated, Recommendations, Scope
from .social_gateway import SocialError
from .social_snapshots import SocialProjection, SocialSnapshots
from .state import Recovery, SettingsStore, atomic_write
from .time_machine import HistoryCreatorUnavailable
from .time_machine_jobs import TimeMachineJobs

MAX_PACKAGE_BYTES = 48 * 1024
MAX_PACKAGES = 64
CardMenuView = GalleryWindow | Literal["history", "community"]
CardDecorationView = GalleryWindow | Literal["community"] | None


class ModuleUnavailable(ValueError):
    pass


class GalleryOutdated(ValueError):
    pass


class ModuleRegistry:
    def __init__(
        self,
        root: Path,
        settings: SettingsStore,
        recovery: Recovery,
        previews: Callable[[int], list[dict[str, object]]],
        gallery: ArchiveGallery | None = None,
        social: SocialSnapshots | None = None,
        recommendations: Recommendations | None = None,
        *,
        content: ContentMirror | None = None,
        card_metadata: CardMetadata | None = None,
        actions: GalleryActions | None = None,
        collections: ArtworkCollections | None = None,
        artist_hiding: ArtistHiding | None = None,
        artwork_details: ArtworkDetailService | None = None,
        seen: SeenStore | None = None,
        time_machine: TimeMachineJobs | None = None,
        profile_features: ProfileFeatures | None = None,
        community: Community | None = None,
        filtered_previews: Callable[[int, Audience], list[dict[str, object]]] | None = None,
    ) -> None:
        self.root = root
        self.settings = settings
        self.recovery = recovery
        self.previews = previews
        self.archive_gallery = gallery
        self.gallery_paging = GalleryPaging()
        self.gallery_builder_ready = False
        self.social = social
        self.recommendations = recommendations
        self.content = content
        self.card_metadata = card_metadata
        self.actions = actions
        self.collections = collections
        self.artist_hiding = artist_hiding
        self.artwork_details = artwork_details
        self.seen = seen
        self.time_machine = time_machine
        self.profile_features = profile_features
        self.community = community
        self.filtered_previews = filtered_previews
        self.lock = threading.RLock()
        self.policy: Callable[[str], bool] = lambda _: True
        self.jobs = JobLedger(self.root / "module-jobs.json")
        self.initialize()

    def initialize(self) -> None:
        import json

        self.packages: dict[str, ModulePackage] = {}
        self.rejected = 0
        self.events: deque[tuple[str, str]] = deque(maxlen=32)
        self.event_at: dict[str, float] = {}
        self.active: set[str] = set()
        self.bindings: dict[str, str] = {}
        location = self.root / "modules"
        self.activation = self.root / "modules-active.json"
        if location.is_dir() and not location.is_symlink() and not location.is_junction():
            for index, folder in enumerate(sorted(islice(location.iterdir(), MAX_PACKAGES + 1))):
                if index >= MAX_PACKAGES:
                    self.rejected += 1
                    break
                try:
                    spec = self._read(folder)
                    if spec.id != folder.name or spec.id in self.packages:
                        raise ModuleUnavailable("Module package identity mismatch.")
                    self.packages[spec.id] = spec
                    self.settings.schemas[spec.id] = ModulePreferences
                except OSError, ModuleUnavailable, ValidationError:
                    self.rejected += 1
        try:
            if self.activation.stat().st_size > 8192 or self.activation.is_symlink():
                return
            active = json.loads(self.activation.read_bytes())
            if isinstance(active, dict):
                self.active = {
                    name
                    for name, permissions in active.items()
                    if name in self.packages and permissions == self._approval(self.packages[name])
                }
        except OSError, ValueError:
            pass

    def _approval(self, package: ModulePackage) -> str:
        # Adding a false-by-default block grant must not revoke old approvals.
        inactive_build_grants = {
            index: {"build"}
            for index, block in enumerate(package.screen)
            if block.kind == "gallery" and not block.build
        }
        return hashlib.sha256(
            (
                self.bindings.get(package.id, "")
                + package.model_dump_json(
                    exclude={"screen": inactive_build_grants} if inactive_build_grants else None,
                )
            ).encode()
        ).hexdigest()

    def restore_approval(self, name: str) -> None:
        import json

        self.active.discard(name)
        if not self.activation.exists() or self.activation.is_symlink():
            return
        try:
            with self.activation.open("rb") as file:
                raw = file.read(8193)
            if len(raw) > 8192:
                return
            rows = json.loads(raw)
        except OSError, ValueError:
            return
        if isinstance(rows, dict) and rows.get(name) == self._approval(self.packages[name]):
            self.active.add(name)

    def revoke_approval(self, name: str) -> None:
        import json

        with self.lock:
            active = self.active - {name}
            state = {key: self._approval(self.packages[key]) for key in sorted(active)}
            atomic_write(self.activation, json.dumps(state, separators=(",", ":")))
            self.active = active

    @staticmethod
    def _read(folder: Path) -> ModulePackage:
        package = folder / "app.json"
        if (
            folder.is_symlink()
            or folder.is_junction()
            or not folder.is_dir()
            or package.is_symlink()
            or not package.is_file()
            or {p.name for p in islice(folder.iterdir(), 2)} != {"app.json"}
        ):
            raise ModuleUnavailable("Only data-only app.json packages can run.")
        with package.open("rb") as handle:
            data = handle.read(MAX_PACKAGE_BYTES + 1)
        if len(data) > MAX_PACKAGE_BYTES:
            raise ModuleUnavailable("Module package is too large.")
        return ModulePackage.model_validate_json(data)

    def _enabled(self, app: str) -> bool:
        return app in self.active and not self.recovery.load().safe_mode and self.policy(app)

    def official_gallery_display(self, app: str) -> bool:
        with self.lock:
            package = self.packages.get(app)
            return bool(
                package
                and self._enabled(app)
                and any(block.kind == "gallery" for block in package.screen)
                and official_manifest(package)
            )

    def run_jobs(
        self,
        now: int,
        authorize_owner: Callable[[], int | None],
        current_owner: Callable[[], int | None],
    ) -> int:
        if not self.jobs.running.acquire(blocking=False):
            return 0
        try:

            def current(name: str, selected: ModulePackage, approval: str) -> bool:
                return (
                    self.packages.get(name) is selected
                    and self._enabled(name)
                    and self._approval(selected) == approval
                )

            with self.lock:
                rows = self.jobs.read()
                due = []
                for name in sorted(self.active):
                    pkg = self.packages[name]
                    if pkg.job is None or not self._enabled(name):
                        continue
                    approval = self._approval(pkg)
                    receipt = rows.get(name)
                    if (
                        receipt
                        and receipt.digest == approval
                        and now < receipt.at + pkg.job.every_hours * 3600
                    ):
                        continue
                    due.append((name, pkg, approval))
                    if len(due) == 2:
                        break
            owner = authorize_owner() if due else None
            if owner is None:
                return 0
            with self.lock:
                rows = {key: value for key, value in rows.items() if key in self.packages}
                completed = 0
                for name, selected, approval in due:
                    if not current(name, selected, approval) or current_owner() != owner:
                        continue
                    revision = self.settings.read().revision
                    measured = self.jobs.measure(
                        now, approval, revision, lambda: min(12, len(self.previews(12)))
                    )
                    if not current(name, selected, approval) or current_owner() != owner:
                        continue
                    rows[name] = measured
                    completed += 1
                if not completed or current_owner() != owner:
                    return 0
                self.jobs.save(rows)
                return completed
        finally:
            self.jobs.running.release()

    def _audience(self, viewer: SessionState | None) -> tuple[Audience | None, str]:
        if self.content is None:
            return None, ""
        settings = self.settings.read().core
        ratings = frozenset(LEVELS[rating] for rating in settings.preview_ratings)
        return self.content.audience(
            viewer.owner_id if viewer and viewer.authenticated else None,
            Switches(
                settings.apply_account_filters,
                settings.apply_artwork_filters,
                settings.apply_tag_filters,
            ),
            max(ratings, default=0),
            ratings=ratings,
        )

    def _scoped_window(self, window: GalleryWindow, viewer: SessionState | None) -> GalleryWindow:
        audience, key = self._audience(viewer)
        return replace(window, audience=audience, policy_key=key)

    @staticmethod
    def _ranking_window(window: GalleryWindow) -> GalleryWindow:
        audience = window.audience
        if audience is None:
            return window
        # Pin the declared policy, not the incidental arrival of tag evidence.
        # Every later read still uses the freshly verified audience.
        revision = audience.rules.generation if audience.rules else None
        return replace(window, policy_key=repr((revision, audience.switches, audience.required)))

    def _gallery_volume_limit(self) -> int | None:
        core = self.settings.read().core
        return core.high_volume_threshold if core.hide_high_volume_creators else None

    def _community_package(self, app: str) -> ModulePackage:
        package = self.packages.get(app)
        if (
            package is None
            or not self._enabled(app)
            or "community.read" not in package.permissions
            or not any(block.kind == "community" for block in package.screen)
        ):
            raise ModuleUnavailable("Community is unavailable.")
        return package

    def _community_owner(self, viewer: SessionState) -> int:
        if not viewer.authenticated or viewer.owner_id is None:
            raise CommunityError("reconnect")
        if viewer.cloud != "online" or self.community is None:
            raise CommunityError("unavailable")
        return viewer.owner_id

    def _community_scope(self, app: str, viewer: SessionState) -> CommunityScope:
        with self.lock:
            package = self._community_package(app)
            owner = self._community_owner(viewer)
            blocks = [block for block in package.screen if block.kind == "community"]
            audience, policy = self._audience(viewer)
            return CommunityScope(
                app,
                owner,
                self._approval(package),
                policy,
                frozenset(LEVELS[rating] for rating in self.settings.read().core.preview_ratings),
                "archive.media" in package.permissions and any(block.media for block in blocks),
                "community.contribute" in package.permissions
                and any(block.contribute for block in blocks),
                audience,
            )

    def community_view(
        self,
        app: str,
        viewer: SessionState,
        cursor: str | None,
        command: CommunityCommand | None,
        *,
        append: bool,
        notice: NoticeMedia | None = None,
        resume: str | None = None,
        prepare: str | None = None,
        progressive: bool = False,
        models: tuple[str, ...] = (),
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        scope = self._community_scope(app, viewer)
        assert self.community is not None

        def allowed() -> bool:
            try:
                return self._community_scope(app, fresh()) == scope
            except ModuleUnavailable, CommunityError:
                return False

        if notice is not None:
            return self.community.notice(scope, notice, allowed, models=models)
        if resume is not None:
            return self.community.resume(scope, resume, allowed)
        if prepare is not None:
            return self.community.prepare(scope, prepare, allowed)
        if command is None:
            return self.community.page(
                scope, cursor, allowed, append=append, progressive=progressive
            )
        return self.community.command(scope, command, allowed)

    def community_media(
        self, app: str, viewer: SessionState, artwork: int, intent: str | None
    ) -> tuple[str, str]:
        scope = self._community_scope(app, viewer)
        assert self.community is not None
        return self.community.media(scope, artwork, intent)

    def community_artwork(
        self,
        app: str,
        viewer: SessionState,
        artwork: int | None,
        creator: int | None,
        destination: GalleryNavigation,
        media_filter: str,
        missing: frozenset[MissingArtwork],
        *,
        models: tuple[str, ...] = (),
    ) -> dict[str, object]:
        with self.lock:
            scope = self._community_scope(app, viewer)
            assert self.community is not None
            return self.community.select_artwork(
                scope, artwork, creator, destination, media_filter, missing, models=models
            )

    def _previews_for(self, count: int, viewer: SessionState | None) -> list[dict[str, object]]:
        audience, _ = self._audience(viewer)
        if audience is None or (
            audience.rules is None and not audience.required and not audience.exclusions
        ):
            return self.previews(count)
        return self.filtered_previews(count, audience) if self.filtered_previews else []

    def prepare_gallery_tags(
        self,
        app: str,
        window: GalleryWindow,
        viewer: SessionState,
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        owner = viewer.owner_id
        content = self.content
        if not viewer.authenticated or owner is None or content is None:
            raise ModuleUnavailable("Content controls are unavailable.")
        with self.lock:
            gallery, _ = self._gallery_for(app)
            window = self._scoped_window(window, viewer)
            ratings = self.settings.read().core.preview_ratings
            overview = gallery.popular(window, ratings, 0, False, metadata_only=True)
            resolved = window.resolved(overview)
            ids = gallery.unchecked_tags(resolved, ratings)
            expected = self._approval(self.packages[app])
            scope = self._ranking_window(window).policy_key

            def current_window() -> GalleryWindow | None:
                current = fresh()
                if not current.authenticated or current.owner_id != owner:
                    return None
                with self.lock:
                    try:
                        self._gallery_for(app)
                        updated = self._scoped_window(resolved, current)
                        if (
                            self._approval(self.packages[app]) == expected
                            and self._ranking_window(updated).policy_key == scope
                            and self.settings.read().core.preview_ratings == ratings
                        ):
                            return updated
                    except ModuleUnavailable:
                        pass
                return None

            def next_tags(attempted: set[int]) -> tuple[int, ...]:
                current = current_window()
                if current is None:
                    raise ContentShape("controls-changed")
                return gallery.unchecked_tags(current, ratings, attempted)

            if ids:
                content.start(owner, "tags", lambda: current_window() is not None, ids, next_tags)
            return {"queued": bool(ids), **content.status(owner)}

    def _has_seen(self, app: str, viewer: SessionState | None) -> bool:
        package = self.packages[app]
        return (
            self.seen is not None
            and viewer is not None
            and viewer.authenticated
            and viewer.owner_id is not None
            and "gallery.history" in package.permissions
            and any(block.kind == "gallery" and block.seen_tracking for block in package.screen)
        )

    def _seen_set(self, app: str, viewer: SessionState | None, day: date) -> frozenset[str]:
        if (
            self.seen is None
            or viewer is None
            or viewer.owner_id is None
            or not self._has_seen(app, viewer)
        ):
            return frozenset()
        return self.seen.names(viewer.owner_id, day)

    def mark_gallery_seen(
        self,
        app: str,
        window: GalleryWindow,
        artworks: Sequence[int],
        viewer: SessionState,
    ) -> tuple[int, tuple[int, ...]]:
        if (
            self.seen is None
            or viewer.owner_id is None
            or window.day is None
            or len(artworks) > MAX_MARK
        ):
            raise ModuleUnavailable("Gallery history is unavailable.")
        with self.lock:
            gallery, _ = self._gallery_for(app)
            if not self._has_seen(app, viewer):
                raise ModuleUnavailable("Gallery history is unavailable.")
            visible = gallery.visible_artworks(
                self._scoped_window(window, viewer),
                self.settings.read().core.preview_ratings,
                artworks,
            )
            return self.seen.record(viewer.owner_id, visible, window.day), tuple(
                ident for ident, _ in visible
            )

    def _decorate_seen(
        self,
        app: str,
        viewer: SessionState | None,
        result: dict[str, object],
    ) -> dict[str, object]:
        if not self._has_seen(app, viewer):
            return result
        seen = self._seen_set(app, viewer, date.fromisoformat(str(result["day"])))
        cards = result.get("cards")
        if isinstance(cards, list):
            assert self.seen is not None and viewer is not None and viewer.owner_id is not None
            seen_art = self.seen.artwork(viewer.owner_id, [int(row["id"]) for row in cards])
            result["cards"] = [
                {
                    **row,
                    "seen": str(row.get("creator", "")).casefold() in seen,
                    "seenArtwork": row["id"] in seen_art,
                }
                for row in cards
            ]
        return result

    def _decorate_gallery(
        self,
        app: str,
        viewer: SessionState | None,
        gallery: ArchiveGallery,
        window: GalleryWindow,
        ratings: tuple[str, ...],
        result: dict[str, object],
    ) -> dict[str, object]:
        result = self._decorate_seen(app, viewer, result)
        cards = result.get("cards")
        if (
            isinstance(cards, list)
            and cards
            and viewer is not None
            and viewer.authenticated
            and viewer.owner_id is not None
            and self.social is not None
            and "gallery.personal" in self.packages[app].permissions
            and any(
                block.kind == "gallery" and block.personal_views
                for block in self.packages[app].screen
            )
        ):
            snapshot, status = self.social.read(viewer.owner_id)
            if snapshot is not None and status["state"] == "ready":
                targets = gallery.visible_card_targets(
                    window.resolved(result), ratings, tuple(int(row["id"]) for row in cards)
                )
                counts = gallery_reaction_badges(snapshot, targets)
                if counts:
                    result["cards"] = [
                        {**row, "frequentReactions": counts[row["id"]]}
                        if row["id"] in counts
                        else row
                        for row in cards
                    ]
        return result

    def _history_for(
        self, app: str, viewer: SessionState | None
    ) -> tuple[int, TimeMachineJobs, SocialSnapshots, bool]:
        if (
            not self._enabled(app)
            or self.time_machine is None
            or self.social is None
            or viewer is None
            or not viewer.authenticated
            or viewer.owner_id is None
        ):
            raise ModuleUnavailable("Time Machine is unavailable.")
        package = self.packages[app]
        blocks = [block for block in package.screen if block.kind == "history"]
        if not blocks or not {"history.walk", "gallery.personal"}.issubset(package.permissions):
            raise ModuleUnavailable("Time Machine is unavailable.")
        return viewer.owner_id, self.time_machine, self.social, any(block.media for block in blocks)

    def history(
        self,
        app: str,
        viewer: SessionState,
        offset: int,
        action: str = "",
        artworks: Sequence[int] = (),
        search: str | None = None,
        creator: int | None = None,
        after: int | None = None,
        missing: frozenset[MissingArtwork] = frozenset(),
        *,
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        with self.lock:
            owner, history, social, can_media = self._history_for(app, viewer)
            digest = self._approval(self.packages[app])
            snap, personal = social.read(owner)
            ratings = self.settings.read().core.preview_ratings
            audience, scope = self._audience(viewer)

            def consent() -> bool:
                with self.lock:
                    try:
                        return (
                            self._history_for(app, fresh())[0] == owner
                            and self._approval(self.packages[app]) == digest
                        )
                    except ModuleUnavailable:
                        return False

            if action == "import":
                social.begin(owner, consent)
                _, personal = social.read(owner)
            if action == "stop":
                history.stop(owner, app)
            if snap is None:
                return {
                    "followed": 0,
                    "prepared": 0,
                    "offset": 0,
                    "pageSize": 12,
                    "hasNext": False,
                    "cards": [],
                    "personal": personal,
                    **history.status(owner, app),
                }
            if search is not None:
                return {
                    "suggestions": history.store.search(
                        owner, snap.followed, ratings, audience, search, missing
                    )
                }
            if creator is not None and creator not in snap.followed:
                raise HistoryCreatorUnavailable("Creator history is unavailable.")
            if action == "prepare":

                def current() -> bool:
                    with self.lock:
                        return (
                            consent()
                            and self._audience(viewer)[1] == scope
                            and self.settings.read().core.preview_ratings == ratings
                            and social.read(owner)[1]["generation"] == personal["generation"]
                        )

                if audience is None or not audience.required or audience.rules is not None:
                    history.begin(
                        owner, app, snap.followed, ratings, audience, current, creator, missing
                    )
            viewed: list[tuple[int, str]] = []
            if action == "seen":
                for artwork in artworks:
                    record = history.store.artwork(owner, snap.followed, ratings, audience, artwork)
                    if (
                        record is None
                        or (creator is not None and record["creator"] != creator)
                        or (artwork, record["thumbnail"], record["media"]) in missing
                    ):
                        continue
                    viewed.append((record["id"], record["name"]))
                    history.store.advance(
                        owner, snap.followed, ratings, audience, artwork, creator, missing
                    )
                if self.seen is not None:
                    self.seen.record(owner, viewed)
            result = history.store.cards(owner, snap.followed, ratings, audience, offset, missing)
            if creator is not None:
                result = {
                    **result,
                    **history.store.creator_page(
                        owner, snap.followed, ratings, audience, creator, after, missing
                    ),
                }
            if isinstance(cards := result.get("cards"), list):
                seen_art = (
                    self.seen.artwork(owner, [row["id"] for row in cards])
                    if self.seen
                    else frozenset()
                )
                for card in cards:
                    if not can_media:
                        card["hasMedia"] = False
                    if self.seen is not None:
                        card["seenArtwork"] = card["id"] in seen_art
            return {
                **result,
                "personal": personal,
                **history.status(owner, app),
                "viewed": [ident for ident, _ in viewed],
                "projection": hashlib.sha256(
                    repr(
                        (owner, digest, tuple(ratings), scope, personal["generation"], creator)
                    ).encode()
                ).hexdigest()[:24],
            }

    def history_media(self, app: str, artwork: int, viewer: SessionState) -> tuple[str, str]:
        with self.lock:
            owner, history, social, media = self._history_for(app, viewer)
            snap, _ = social.read(owner)
            if snap is not None and media:
                ratings = self.settings.read().core.preview_ratings
                audience, _ = self._audience(viewer)
                row = history.store.artwork(owner, snap.followed, ratings, audience, artwork)
                if row is not None and isinstance(row["thumbnail"], str):
                    return row["thumbnail"], row["media"]
            raise ModuleUnavailable("History media is unavailable.")

    def erase_private_discovery(
        self, viewer: SessionState, *, fresh: Callable[[], SessionState]
    ) -> None:
        """Retire this owner's local analysis without touching credentials or gallery data."""
        with self.lock:
            checked = fresh()
            owner = checked.owner_id
            if (
                not viewer.authenticated
                or not checked.authenticated
                or owner is None
                or owner != viewer.owner_id
                or self.social is None
            ):
                raise ModuleUnavailable("Local discovery data is unavailable.")
            if self.recommendations is not None:
                self.recommendations.erase(owner)
            if self.profile_features is not None:
                self.profile_features.erase(owner)
            if self.time_machine is not None:
                self.time_machine.stop_for_owner(owner)
            self.social.erase(owner)
            counts = set()
            if self.card_metadata is not None:
                counts.add(self.card_metadata.counts)
            if self.recommendations is not None:
                counts.add(self.recommendations.counts)
            for store in counts:
                store.erase(owner)

    def _profile_for(
        self, app: str, viewer: SessionState
    ) -> tuple[int, SocialSnapshots, ProfileFeatures, bool]:
        if (
            not self._enabled(app)
            or not viewer.authenticated
            or viewer.owner_id is None
            or self.social is None
            or self.profile_features is None
        ):
            raise ModuleUnavailable("My Profile is unavailable.")
        package = self.packages[app]
        blocks = [block for block in package.screen if block.kind == "profile"]
        if not blocks or not {"profile.insights", "gallery.personal"}.issubset(package.permissions):
            raise ModuleUnavailable("My Profile is unavailable.")
        return (
            viewer.owner_id,
            self.social,
            self.profile_features,
            viewer.social_write
            and self.actions is not None
            and "gallery.actions" in package.permissions
            and any(block.social_actions for block in blocks),
        )

    def schedule_profile(self, active_owner: Callable[[], int | None]) -> None:
        """Schedule a declared profile workflow only with live owner and exact app consent."""
        with self.lock:
            social = self.social
            if social is None or self.profile_features is None:
                return
            eligible = tuple(
                (app, self._approval(package))
                for app, package in self.packages.items()
                if {"profile.insights", "gallery.personal"}.issubset(package.permissions)
                and any(block.kind == "profile" for block in package.screen)
                and self._enabled(app)
            )
            if not eligible:
                return
            owner = active_owner()
            if owner is None:
                return

            def allowed(app: str, approval: str) -> bool:
                with self.lock:
                    return (
                        self._enabled(app)
                        and self._approval(self.packages[app]) == approval
                        and active_owner() == owner
                    )

            for app, approval in eligible:
                if social.schedule_enabled(owner, approval):
                    social.schedule(
                        owner,
                        app,
                        approval,
                        partial(allowed, app, approval),
                    )
                    break

    def profile(
        self,
        app: str,
        viewer: SessionState,
        action: str = "",
        creator: int | None = None,
        desired: bool | None = None,
        *,
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        with self.lock:
            owner, social, features, write = self._profile_for(app, viewer)
            approval = self._approval(self.packages[app])
            snap, personal = social.read(owner)
            audience, policy = self._audience(viewer)
            ratings = tuple(self.settings.read().core.preview_ratings)
            stable_rules = (
                (
                    audience.required,
                    audience.rules.generation if audience.rules else None,
                    audience.switches,
                    tuple(sorted(audience.exclusions)),
                )
                if audience
                else None
            )
            scope = hashlib.sha256(
                repr((approval, personal["generation"], ratings, stable_rules)).encode()
            ).hexdigest()

            def approved() -> bool:
                with self.lock:
                    try:
                        return (
                            self._profile_for(app, fresh())[0] == owner
                            and self._approval(self.packages[app]) == approval
                        )
                    except ModuleUnavailable:
                        return False

            if action == "import":
                if not approved():
                    raise ModuleUnavailable("My Profile is unavailable.")
                social.begin(owner, approved, profile=app, approval=approval)
                _, personal = social.read(owner)
            if action in {"stop-import", "stop-analysis"}:
                if not approved():
                    raise ModuleUnavailable("My Profile is unavailable.")
                if action == "stop-import":
                    social.cancel_profile(owner, app, approval)
                    _, personal = social.read(owner)
                else:
                    features.cancel(owner, scope)
            if action == "schedule":
                if desired is None or not approved():
                    raise ModuleUnavailable("My Profile is unavailable.")
                social.set_schedule(owner, app, approval, desired)
                _, personal = social.read(owner)
            if action == "analyze" and snap is not None and ratings:
                if not approved():
                    raise ModuleUnavailable("My Profile is unavailable.")

                def current() -> bool:
                    with self.lock:
                        checked = fresh()
                        return (
                            checked.authenticated
                            and checked.owner_id == owner
                            and self._enabled(app)
                            and self._approval(self.packages[app]) == approval
                            and social.read(owner)[1]["generation"] == personal["generation"]
                            and self.settings.read().core.preview_ratings == ratings
                            and self._audience(checked)[1] == policy
                        )

                omitted = (
                    audience.rules.tag_names
                    if audience and audience.rules and audience.switches.tags
                    else frozenset()
                )
                features.begin(
                    owner, scope, ratings, omitted, current, activity_generation=snap.generation
                )

            def is_visible(ident: int, name: str, checked: SessionState = viewer) -> bool:
                current, _ = self._audience(checked)
                return current is None or current.allows(0, ident, name, skip_tags=True)

            if action not in {"follow", "follow-status"}:
                summary = profile_summary(
                    snap,
                    lambda ident, name: (
                        audience is None or audience.allows(0, ident, name, skip_tags=True)
                    ),
                )
                creators = []
                for key in ("worthFollowing", "topCreators"):
                    rows = summary.get(key)
                    if isinstance(rows, list):
                        creators.extend(rows)
                counts = (
                    self.card_metadata.counts
                    if self.card_metadata is not None
                    else self.recommendations.counts
                    if self.recommendations is not None
                    else None
                )
                if counts is not None and creators:
                    now = counts.clock()
                    try:
                        observations = counts.lookup(
                            owner, tuple(dict.fromkeys(row["id"] for row in creators))
                        )
                    except OSError, sqlite3.Error, ValueError:
                        observations = {}
                    for row in creators:
                        if (known := observations.get(row["id"])) is not None:
                            row["followers"] = known.count
                            row["followersFresh"] = known.fresh(now)
                return {
                    **summary,
                    "accountName": viewer.owner_name,
                    "personal": personal,
                    "importProgress": social.profile_progress(owner, app),
                    "automaticRefresh": social.schedule_enabled(owner, approval),
                    "analysis": features.status(owner, scope),
                    "canFollow": write,
                }
            actions = self.actions
            if (
                actions is None
                or not write
                or snap is None
                or creator is None
                or (action == "follow" and desired is None)
            ):
                raise ModuleUnavailable("Follow action is unavailable.")
            name = snap.creator_name(creator)
            if (
                not name
                or creator == owner
                or snap.creator_reactions(creator) < WORTH_FOLLOWING
                or not is_visible(creator, name)
            ):
                raise ModuleUnavailable("Follow action is unavailable.")

        def still_allowed() -> bool:
            with self.lock:
                checked = fresh()
                try:
                    checked_owner, _, _, checked_write = self._profile_for(app, checked)
                except ModuleUnavailable:
                    return False
                current, state = social.read(owner)
                return (
                    checked_owner == owner
                    and checked_write
                    and self._approval(self.packages[app]) == approval
                    and state["generation"] == personal["generation"]
                    and bool(
                        current
                        and current.creator_reactions(creator) >= WORTH_FOLLOWING
                        and current.creator_name(creator) == name
                        and is_visible(creator, name, checked)
                    )
                )

        target = Target(0, creator)
        result = (
            actions.status(owner, target, still_allowed)
            if desired is None
            else actions.apply(
                owner, target, ActionCommand(kind="follow", desired=desired), still_allowed
            )
        )
        if not still_allowed():
            raise ModuleUnavailable("Follow action is unavailable.")
        observed = result.get("following")
        generation = personal["generation"]
        if isinstance(observed, bool) and isinstance(generation, str):
            try:
                updated = social.apply_confirmed_follow(owner, generation, creator, observed)
            except OSError, SocialError:
                updated = None
            if updated is not None:
                result["followedCreators"] = len(updated.followed)
                controls, _ = self._audience(fresh())
                result["worthFollowingCount"] = worth_overview(
                    updated,
                    lambda ident, name: (
                        controls is None or controls.allows(0, ident, name, skip_tags=True)
                    ),
                )[1]
        return result

    def gallery_media_preference(
        self, app: str, value: GalleryMediaType | None = None, *, if_missing: bool = False
    ) -> tuple[GalleryMediaType, bool]:
        with self.lock:
            self._gallery_for(app)
            if value is not None:
                return self.settings.update_gallery_media(app, value, if_missing=if_missing)
            saved = self.settings.read().gallery_media.get(app)
            return (saved or "all"), saved is not None

    def _gallery_for(self, app: str) -> tuple[ArchiveGallery, bool]:
        if not self._enabled(app) or self.archive_gallery is None:
            raise ModuleUnavailable("App gallery is unavailable.")
        package = self.packages[app]
        blocks = [block for block in package.screen if block.kind == "gallery"]
        if "archive.gallery" not in package.permissions or not blocks:
            raise ModuleUnavailable("App gallery is unavailable.")
        return self.archive_gallery, any(block.media for block in blocks)

    def calendar(
        self, app: str, month: date, viewer: SessionState, *, fresh: Callable[[], SessionState]
    ) -> dict[str, object]:
        with self.lock:
            gallery, _ = self._gallery_for(app)
            levels = self.settings.read().core.preview_ratings
            approval = self._approval(self.packages[app])
        result = gallery_calendar(gallery.archive, month, levels)
        with self.lock:
            live = fresh()
            if (
                not live.authenticated
                or live.owner_id != viewer.owner_id
                or not self._enabled(app)
                or self._approval(self.packages[app]) != approval
                or self.settings.read().core.preview_ratings != levels
            ):
                raise ModuleUnavailable("Saved-day coverage is unavailable.")
        return result

    def duplicate_hashes(
        self,
        archive: Archive,
        window: GalleryWindow | None,
        viewer: SessionState,
        fresh: Callable[[], SessionState],
    ) -> DuplicateReport:
        with self.lock:
            if not viewer.authenticated or viewer.owner_id is None:
                raise ModuleUnavailable("Archive hash statistics are unavailable.")
            audience, policy = self._audience(viewer)
            ratings = self.settings.read().core.preview_ratings
        hashes = duplicate_report(archive, ratings, audience, window)
        with self.lock:
            live = fresh()
            if (
                not live.authenticated
                or live.owner_id != viewer.owner_id
                or self.settings.read().core.preview_ratings != ratings
                or self._audience(live)[1] != policy
            ):
                raise ModuleUnavailable("Archive hash statistics are unavailable.")
        return hashes

    def _may_build(self, app: str) -> str:
        self._gallery_for(app)
        package = self.packages[app]
        if (
            not self.gallery_builder_ready
            or "archive.build" not in package.permissions
            or not any(block.kind == "gallery" and block.build for block in package.screen)
        ):
            raise ModuleUnavailable("Gallery collection is unavailable.")
        return self._approval(package)

    def build_scope(self, app: str, selection: BuildSelection, viewer: SessionState) -> BuildScope:
        with self.lock:
            if not viewer.authenticated or viewer.owner_id is None:
                raise ModuleUnavailable("Gallery collection is unavailable.")
            return BuildScope(
                owner=viewer.owner_id, app=app, approval=self._may_build(app), selection=selection
            )

    def build_allowed(self, scope: BuildScope) -> bool:
        with self.lock:
            try:
                return self._may_build(scope.app) == scope.approval
            except ModuleUnavailable:
                return False

    def _personal_for(self, app: str, view: PersonalView | None) -> SocialSnapshots:
        self._gallery_for(app)
        package = self.packages[app]
        if (
            self.social is None
            or "gallery.personal" not in package.permissions
            or not any(
                block.kind == "gallery"
                and block.personal_views
                and (view is None or view in block.personal_views)
                for block in package.screen
            )
        ):
            raise ModuleUnavailable("Personal gallery is unavailable.")
        return self.social

    def gallery_personal_status(self, app: str, viewer: SessionState) -> dict[str, object]:
        owner = viewer.owner_id
        if not viewer.authenticated or owner is None:
            raise ModuleUnavailable("Personal gallery is unavailable.")
        with self.lock:
            return self._personal_for(app, None).read(owner)[1]

    def refresh_gallery(self, app: str, viewer: SessionState) -> dict[str, object]:
        owner = viewer.owner_id
        if not viewer.authenticated or owner is None:
            raise ModuleUnavailable("Personal gallery is unavailable.")
        with self.lock:
            social = self._personal_for(app, None)
            expected = self._approval(self.packages[app])

            def allowed() -> bool:
                with self.lock:
                    try:
                        return (
                            self._personal_for(app, None) is social
                            and self._approval(self.packages[app]) == expected
                        )
                    except ModuleUnavailable:
                        return False

            social.begin(owner, allowed)
            return social.read(owner)[1]

    def _ranking_context(
        self,
        app: str,
        window: GalleryWindow,
        view: PlanView,
        viewer: SessionState,
        *,
        preparing: bool = False,
    ) -> tuple[Recommendations, SocialSnapshots, SocialProjection, Scope]:
        gallery, _ = self._gallery_for(app)
        social = self._personal_for(app, view)
        service = self.recommendations
        owner = viewer.owner_id
        if (
            owner is None
            or not viewer.authenticated
            or service is None
            or "gallery.recommend" not in self.packages[app].permissions
        ):
            raise ModuleUnavailable("Recommendations are unavailable.")
        snap, status = social.read(owner)
        if snap is None or (preparing and status["refreshing"]):
            raise ModuleUnavailable("Finish importing your follows and reactions first.")
        ratings = self.settings.read().core.preview_ratings
        window = replace(
            self._scoped_window(window, viewer), volume_limit=self._gallery_volume_limit()
        )
        resolved = window.resolved(gallery.popular(window, ratings, 0, False, metadata_only=True))
        return (
            service,
            social,
            snap,
            Scope(
                app,
                self._approval(self.packages[app]),
                owner,
                snap.generation,
                self._ranking_window(resolved),
                tuple(ratings),
                projection=window.policy_key,
            ),
        )

    def recommendation_status(
        self, app: str, window: GalleryWindow, view: PlanView, viewer: SessionState
    ) -> dict[str, object]:
        with self.lock:
            service, _, _, scope = self._ranking_context(app, window, view, viewer)
            return service.status(scope, view)

    def prepare_gallery(
        self,
        app: str,
        window: GalleryWindow,
        view: PlanView,
        viewer: SessionState,
        fresh: Callable[[], SessionState] | None = None,
    ) -> None:
        with self.lock:
            service, social, snap, scope = self._ranking_context(
                app, window, view, viewer, preparing=True
            )
            owner = scope.owner

            def allowed() -> bool:
                if fresh is not None:
                    current = fresh()
                    if not current.authenticated or current.owner_id != owner:
                        return False
                with self.lock:
                    try:
                        return (
                            self._personal_for(app, view) is social
                            and self._approval(self.packages[app]) == scope.approval
                            and self.settings.read().core.preview_ratings == scope.ratings
                            and self._audience(viewer)[1] == scope.projection
                            and self._gallery_volume_limit() == scope.window.volume_limit
                            and social.read(owner)[1]["generation"] == scope.signal
                            and not social.read(owner)[1]["refreshing"]
                        )
                    except ModuleUnavailable:
                        return False

            assert scope.window.day is not None
            service.begin(
                scope,
                snap,
                viewer.owner_name,
                allowed,
                self._seen_set(app, viewer, scope.window.day),
            )

    def _browse_gallery(
        self,
        app: str,
        gallery: ArchiveGallery,
        window: GalleryWindow,
        ratings: tuple[str, ...],
        offset: int,
        media: bool,
        viewer: SessionState | None,
        order: GalleryOrder | None,
        generation: object,
        preserve_order: bool,
        page_order: str | None,
    ) -> dict[str, object]:
        def scope(selected: GalleryWindow) -> PagingScope:
            if selected.day is None:
                raise GalleryOutdated("The gallery page requires a selected archive window.")
            audience = selected.audience
            rules = (
                (audience.rules.generation, audience.switches)
                if audience is not None and audience.rules is not None
                else (selected.policy_key, None)
            )
            return PagingScope(
                app=app,
                approval=self._approval(self.packages[app]),
                owner=viewer.owner_id if viewer else None,
                day=selected.day.isoformat(),
                segment=selected.segment,
                media=selected.media_type,
                models=selected.selected_models,
                ratings=ratings,
                content_key=repr(rules),
                mode=order.view if order else "popular",
                personal_generation=generation if isinstance(generation, str) else None,
                volume_limit=selected.volume_limit,
            )

        if page_order:
            try:
                candidates, frame, has_next = self.gallery_paging.page(
                    page_order,
                    scope(window),
                    offset,
                )
            except GalleryPageExpired as error:
                raise GalleryOutdated("Gallery reading scope changed.") from error
            ids = tuple(ident for card in candidates if isinstance(ident := card.get("id"), int))
            eligible = gallery.visible_artists(window, ratings, ids)
            visible = [
                {**card, "hasMedia": bool(media and card["hasMedia"])}
                for card in candidates
                if isinstance(ident := card.get("id"), int)
                and isinstance(name := card.get("creator"), str)
                and eligible.get(ident) == name.casefold()
            ]
            frame.update(cards=visible, offset=offset, hasNext=has_next, pageOrder=page_order)
            frame["countsAtStart"] = frame.pop("_policyAtStart", None) != window.policy_key or len(
                visible
            ) != len(ids)
            return frame

        try:
            frame = gallery.popular(
                window,
                ratings,
                offset,
                media,
                order,
                retain_order=preserve_order,
                viewed_creators=lambda day: self._seen_set(app, viewer, day),
            )
        except SocialError as error:
            if str(error) != "snapshot-expired":
                raise
            raise GalleryOutdated("Personal signals changed.") from error
        cards = frame.pop("archiveOrder", None)
        if preserve_order and isinstance(cards, list) and cards:
            # Internal ordering never leaves core. Publish only the current page
            # and an opaque owner/package-bound ticket.
            base = {
                key: value
                for key, value in frame.items()
                if key not in {"cards", "offset", "hasNext"}
            }
            base["_policyAtStart"] = window.policy_key
            frame["pageOrder"] = self.gallery_paging.begin(
                scope(window.resolved(frame)), cards, base
            )
        return frame

    def gallery(
        self,
        app: str,
        window: GalleryWindow,
        offset: int,
        view: PersonalView | None = None,
        viewer: SessionState | None = None,
        generation: str | None = None,
        preserve_order: bool = False,
        page_order: str | None = None,
    ) -> dict[str, object]:
        with self.lock:
            gallery, media = self._gallery_for(app)
            ratings = self.settings.read().core.preview_ratings
            window = replace(
                self._scoped_window(window, viewer), volume_limit=self._gallery_volume_limit()
            )
            content = (
                {"needsTags": True, **self.content.status(viewer.owner_id)}
                if self.content is not None
                and viewer is not None
                and viewer.owner_id is not None
                and window.audience is not None
                and window.audience.needs_tag_evidence
                else None
            )
            if view is None:
                return self._decorate_gallery(
                    app,
                    viewer,
                    gallery,
                    window,
                    ratings,
                    {
                        **self._browse_gallery(
                            app,
                            gallery,
                            window,
                            ratings,
                            offset,
                            media,
                            viewer,
                            None,
                            None,
                            preserve_order,
                            page_order,
                        ),
                        "content": content,
                    },
                )
            if viewer is None or not viewer.authenticated or viewer.owner_id is None:
                raise ModuleUnavailable("Personal gallery is unavailable.")
            social = self._personal_for(app, view)
            snap, status = social.read(viewer.owner_id)
            if view in ("for-you", "emerging"):
                service = self.recommendations
                if service is None or "gallery.recommend" not in self.packages[app].permissions:
                    raise ModuleUnavailable("Recommendations are unavailable.")
                result = gallery.popular(window, ratings, offset, media, metadata_only=True)
                if snap is None:
                    return self._decorate_gallery(
                        app,
                        viewer,
                        gallery,
                        window,
                        ratings,
                        {**result, "personal": status, "content": content},
                    )
                scope = Scope(
                    app,
                    self._approval(self.packages[app]),
                    viewer.owner_id,
                    snap.generation,
                    self._ranking_window(window.resolved(result)),
                    tuple(ratings),
                    projection=window.policy_key,
                )
                try:
                    if view == "for-you" and not offset and generation is None:
                        service.prepare_preview(
                            scope,
                            snap,
                            viewer.owner_name,
                            self._seen_set(app, viewer, scope.window.day)
                            if scope.window.day is not None
                            else frozenset(),
                        )
                    cards, has_next, recommendation = service.read(
                        scope, view, offset, generation, media
                    )
                except RecommendationOutdated as error:
                    raise GalleryOutdated("Prepared recommendations changed.") from error
                counts = recommendation.pop("counts")
                counts_at_start = recommendation.pop("countsAtStart", False)
                return self._decorate_gallery(
                    app,
                    viewer,
                    gallery,
                    window,
                    ratings,
                    {
                        **result,
                        "cards": cards,
                        "hasNext": has_next,
                        "personal": status,
                        "recommendation": recommendation,
                        "counts": counts,
                        "countsAtStart": counts_at_start,
                        "content": content,
                    },
                )
            if (
                generation is not None
                and generation != status["generation"]
                or offset
                and not generation
            ):
                raise GalleryOutdated("Personal signals changed.")
            result = self._browse_gallery(
                app,
                gallery,
                window,
                ratings,
                offset,
                media,
                viewer,
                GalleryOrder(view, snap, viewer.owner_name),
                status["generation"],
                preserve_order,
                page_order,
            )
            return self._decorate_gallery(
                app,
                viewer,
                gallery,
                window,
                ratings,
                {**result, "personal": status, "content": content},
            )

    def gallery_action(
        self,
        app: str,
        window: CardDecorationView,
        artwork: int,
        viewer: SessionState,
        command: ActionCommand | None = None,
        *,
        fresh: Callable[[], SessionState],
        confirm_totals: bool = False,
        follow_control: bool = False,
    ) -> dict[str, object]:
        owner, actions = viewer.owner_id, self.actions
        if not viewer.authenticated or not viewer.social_write or owner is None or actions is None:
            raise ModuleUnavailable("Account actions are unavailable.")
        if follow_control and (
            confirm_totals or (command is not None and command.kind != "follow")
        ):
            raise ModuleUnavailable("Follow controls are unavailable.")

        def scoped_target(ident: int, creator: int | None, may_follow: bool = True) -> Target:
            if not follow_control:
                return Target(ident, creator, follow_allowed=may_follow)
            if not may_follow or creator is None or creator == owner:
                raise ModuleUnavailable("Follow controls are unavailable.")
            # The caller's exact artwork is still revalidated. The provider
            # read is following-only and cannot expose its reactions.
            return Target(0, creator)

        def target(current: SessionState) -> Target:
            if not current.authenticated or not current.social_write or current.owner_id != owner:
                raise ModuleUnavailable("Account actions are unavailable.")
            if window == "community":
                try:
                    scope = self._community_scope(app, current)
                    package = self.packages[app]
                    permission = (
                        "artwork.follow.write" if follow_control else "artwork.reactions.write"
                    )
                    if permission not in package.permissions or not any(
                        block.kind == "community"
                        and (block.follow_writes if follow_control else block.reaction_writes)
                        for block in package.screen
                    ):
                        raise ModuleUnavailable("Account actions are unavailable.")
                    assert self.community is not None
                    card = self.community.card_action_target(scope, artwork)
                    return scoped_target(card.id, card.creator, may_follow=follow_control)
                except CommunityError:
                    raise ModuleUnavailable("Account actions are unavailable.") from None
            if window is None:
                _, history, social, _ = self._history_for(app, current)
                package = self.packages[app]
                snap, _ = social.read(owner)
                if (
                    snap is None
                    or "gallery.actions" not in package.permissions
                    or not any(
                        block.kind == "history" and block.social_actions for block in package.screen
                    )
                ):
                    raise ModuleUnavailable("Account actions are unavailable.")
                audience, _ = self._audience(current)
                historical = history.store.artwork(
                    owner,
                    snap.followed,
                    self.settings.read().core.preview_ratings,
                    audience,
                    artwork,
                )
                if historical is None:
                    raise ModuleUnavailable("Account actions are unavailable.")
                return scoped_target(historical["id"], historical["creator"])
            gallery, _ = self._gallery_for(app)
            package = self.packages[app]
            if "gallery.actions" not in package.permissions or not any(
                block.kind == "gallery" and block.social_actions for block in package.screen
            ):
                raise ModuleUnavailable("Account actions are unavailable.")
            row = gallery.action_target(
                self._scoped_window(window, current),
                self.settings.read().core.preview_ratings,
                artwork,
            )
            if row is None:
                raise ModuleUnavailable("Account actions are unavailable.")
            return scoped_target(*row)

        with self.lock:
            located = target(viewer)
            approval = self._approval(self.packages[app])
            social = self.social
            saved_generation = (
                social.read(owner)[1]["generation"]
                if social is not None
                and isinstance(window, GalleryWindow)
                and located.creator is not None
                and (command is None or command.kind == "follow")
                else None
            )

        def allowed() -> bool:
            current = fresh()
            with self.lock:
                try:
                    return (
                        target(current) == located
                        and self._approval(self.packages[app]) == approval
                    )
                except ModuleUnavailable:
                    return False

        result = (
            actions.status(owner, located, allowed, confirm_totals=confirm_totals)
            if command is None
            else actions.apply(owner, located, command, allowed, confirm_totals=confirm_totals)
        )
        if not allowed():
            raise ModuleUnavailable("Account actions are unavailable.")
        if (
            social is not None
            and located.creator is not None
            and isinstance(saved_generation, str)
            and isinstance(observed := result.get("following"), bool)
        ):
            try:
                social.apply_confirmed_follow(owner, saved_generation, located.creator, observed)
            except OSError, SocialError:
                # A saved activity update cannot turn a confirmed provider action into a retry.
                pass
        return result

    def _scoped_card_menu(
        self,
        app: str,
        artwork: int,
        window: CardMenuView,
        viewer: SessionState,
        permission: Literal["artwork.collections", "artwork.hide-creator"],
    ) -> tuple[CardTarget, str]:
        if not self._enabled(app):
            raise ModuleUnavailable("This artwork action is unavailable.")
        package = self.packages[app]
        kind = "gallery" if isinstance(window, GalleryWindow) else window
        if permission not in package.permissions or not any(
            block.kind in ("gallery", "history", "community")
            and block.kind == kind
            and (
                block.collection_actions
                if permission == "artwork.collections"
                else block.hide_artist
            )
            for block in package.screen
        ):
            raise ModuleUnavailable("This artwork action is unavailable.")
        ratings = self.settings.read().core.preview_ratings
        target: CardTarget
        if isinstance(window, GalleryWindow):
            gallery, _ = self._gallery_for(app)
            targets = gallery.visible_card_targets(
                self._scoped_window(window, viewer), ratings, (artwork,)
            )
            if len(targets) != 1:
                raise ModuleUnavailable("This artwork action is unavailable.")
            target = targets[0]
        elif window == "history":
            owner, history, social, _ = self._history_for(app, viewer)
            audience, _ = self._audience(viewer)
            snapshot, _ = social.read(owner)
            row = (
                history.store.artwork(owner, snapshot.followed, ratings, audience, artwork)
                if snapshot is not None
                else None
            )
            if row is None:
                raise ModuleUnavailable("This artwork action is unavailable.")
            target = (row["id"], row["name"], row["creator"])
        else:
            try:
                scope = self._community_scope(app, viewer)
                assert self.community is not None
                record = self.community.card_action_target(scope, artwork)
            except CommunityError:
                raise ModuleUnavailable("This artwork action is unavailable.") from None
            target = (record.id, record.username, record.creator)
        return target, self._approval(package)

    def gallery_hide_artist(
        self,
        app: str,
        artwork: int,
        window: CardMenuView,
        first: SessionState,
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        owner, service = first.owner_id, self.artist_hiding
        if not first.authenticated or owner is None or service is None:
            raise ModuleUnavailable("Hiding artists is unavailable.")

        def binding(viewer: SessionState) -> tuple[CardTarget, str]:
            if not viewer.authenticated or viewer.owner_id != owner:
                raise ModuleUnavailable("Hiding artists is unavailable.")
            target = self._scoped_card_menu(app, artwork, window, viewer, "artwork.hide-creator")
            if not viewer.user_write:
                raise ArtistGrantRequired(
                    "Sign out and back in to allow Civitai Content Control changes."
                )
            return target

        with self.lock:
            located, approval = binding(first)
        _, name, creator = located

        def allowed() -> bool:
            viewer = fresh()
            try:
                with self.lock:
                    return binding(viewer) == (located, approval)
            except ModuleUnavailable, ArtistGrantRequired:
                return False

        result = service.hide(owner, creator, name, allowed)
        # The confirmed mirror can now make the target ineligible. Delivery
        # must recheck authority without demanding access to the hidden work.
        viewer = fresh()
        with self.lock:
            if (
                not viewer.authenticated
                or not viewer.user_write
                or viewer.owner_id != owner
                or window == "community"
                and viewer.cloud != "online"
                or not self._enabled(app)
                or self._approval(self.packages[app]) != approval
            ):
                raise ModuleUnavailable("Hiding artists is unavailable.")
        return result

    def gallery_collections(
        self,
        app: str,
        artwork: int,
        window: CardMenuView,
        first: SessionState,
        fresh: Callable[[], SessionState],
        selection: int | None,
    ) -> dict[str, object]:
        owner, service = first.owner_id, self.collections
        if not first.authenticated or owner is None or service is None:
            raise ModuleUnavailable("Artwork collections are unavailable.")

        def binding(viewer: SessionState) -> tuple[CardTarget, str]:
            if not viewer.authenticated or viewer.owner_id != owner:
                raise ModuleUnavailable("Artwork collections are unavailable.")
            target = self._scoped_card_menu(app, artwork, window, viewer, "artwork.collections")
            if (
                not viewer.collections_read
                or selection is not None
                and not viewer.collections_write
            ):
                raise CollectionGrantRequired(
                    "Sign out and back in to allow Civitai collection access."
                )
            return target

        with self.lock:
            anchor = binding(first)

        def allowed() -> bool:
            viewer = fresh()
            try:
                with self.lock:
                    return binding(viewer) == anchor
            except ModuleUnavailable, CollectionGrantRequired:
                return False

        if selection is None:
            choices = service.list(owner, allowed)
            resolved = fresh()
            with self.lock:
                if binding(resolved) != anchor:
                    raise ModuleUnavailable("Artwork collections are unavailable.")
            return {"collections": choices, "canSave": resolved.collections_write}
        return service.add(owner, artwork, selection, allowed)

    def _gallery_decorations_scope(
        self,
        app: str,
        window: CardDecorationView,
        artworks: tuple[int, ...],
        viewer: SessionState,
    ) -> tuple[tuple[CardTarget, ...], bool, bool, str]:
        ratings = self.settings.read().core.preview_ratings
        targets: tuple[CardTarget, ...]
        if window == "community":
            collected: list[CardTarget] = []
            try:
                scope = self._community_scope(app, viewer)
                assert self.community is not None
                for ident in artworks:
                    try:
                        card = self.community.card_action_target(scope, ident)
                    except CommunityError:
                        continue
                    collected.append((card.id, card.username, card.creator))
            except CommunityError:
                raise ModuleUnavailable("Card metadata is unavailable.") from None
            targets, media = tuple(collected), scope.media
        elif window is None:
            owner, history, social, media = self._history_for(app, viewer)
            snapshot, _ = social.read(owner)
            audience, _ = self._audience(viewer)
            targets = (
                tuple(
                    (row["id"], row["name"], row["creator"])
                    for row in history.store.artworks(
                        owner, snapshot.followed, ratings, audience, artworks
                    )
                )
                if snapshot is not None
                else ()
            )
        else:
            gallery, media = self._gallery_for(app)
            targets = gallery.visible_card_targets(
                self._scoped_window(window, viewer), ratings, artworks
            )
        package = self.packages[app]
        kind = "history" if window is None else "community" if window == "community" else "gallery"
        if kind == "community":
            reactions = (
                viewer.social_write
                and "artwork.reactions.read" in package.permissions
                and any(
                    block.kind == "community" and block.reaction_state for block in package.screen
                )
            )
        else:
            reactions = (
                viewer.social_write
                and "gallery.actions" in package.permissions
                and any(
                    block.kind in ("gallery", "history")
                    and block.kind == kind
                    and block.social_actions
                    for block in package.screen
                )
            )
        return targets, media, reactions, self._approval(package)

    def gallery_decorations(
        self,
        app: str,
        window: CardDecorationView,
        artworks: tuple[int, ...],
        viewer: SessionState,
        fresh: Callable[[], SessionState],
    ) -> tuple[dict[int, dict[str, object]], Callable[[SessionState], bool]]:
        owner, service = viewer.owner_id, self.card_metadata
        if not viewer.authenticated or owner is None or service is None:
            raise ModuleUnavailable("Card metadata is unavailable.")
        with self.lock:
            scope = self._gallery_decorations_scope(app, window, artworks, viewer)
            package = self.packages[app]
            follow_enabled = viewer.social_write and (
                (
                    "artwork.follow.read" in package.permissions
                    and any(
                        block.kind == "community" and block.follow_state for block in package.screen
                    )
                )
                if window == "community"
                else scope[2]
            )

        def allowed(current: SessionState) -> bool:
            if (
                not current.authenticated
                or current.owner_id != owner
                or (follow_enabled and not current.social_write)
            ):
                return False
            with self.lock:
                try:
                    return self._gallery_decorations_scope(app, window, artworks, current) == scope
                except ModuleUnavailable:
                    return False

        targets, media, reactions, _ = scope

        def current_allowed() -> bool:
            return allowed(fresh())

        archive = (
            self.archive_gallery.archive
            if self.archive_gallery is not None and isinstance(window, GalleryWindow) and reactions
            else None
        )
        try:
            stored = (
                targets_for(archive, tuple(ident for ident, _, _ in targets))
                if archive is not None
                else {}
            )
        except sqlite3.Error, OSError:
            stored = {}
        observed_at = int(time.time())

        def observe(ids: tuple[int, ...], values: list[object]) -> None:
            if archive is None or not isinstance(window, GalleryWindow):
                return
            verified = [
                item
                for ident, raw in zip(ids, values, strict=False)
                if (target := stored.get(ident)) is not None
                and (item := inspect_observation(raw, target)) is not None
            ]
            try:
                store_observations(
                    archive,
                    verified,
                    observed_at,
                    current_allowed,
                    allow_model_change=not window.selected_models,
                )
            except ArchiveError, sqlite3.Error, OSError:
                # An optional local update must not turn healthy provider decoration into an error.
                pass

        rows = service.read(
            owner, targets, reactions, media, current_allowed, observe=observe if stored else None
        )
        if follow_enabled and self.actions is not None:
            followed = self.actions.follow_projection(
                owner,
                frozenset(creator for _, _, creator in targets if creator is not None),
                current_allowed,
            )
            for ident, _, creator in targets:
                if creator is not None and creator in followed:
                    rows.setdefault(ident, {})["follow"] = {
                        "creator": creator,
                        "following": followed[creator],
                    }
        return rows, allowed

    def gallery_creator_avatar(
        self, app: str, window: CardDecorationView, artwork: int, viewer: SessionState
    ) -> str:
        with self.lock:
            targets, media, _, _ = self._gallery_decorations_scope(app, window, (artwork,), viewer)
            if (
                viewer.authenticated
                and viewer.owner_id is not None
                and self.card_metadata
                and media
                and targets
            ):
                _, name, creator = targets[0]
                if source := self.card_metadata.avatar(viewer.owner_id, name, creator):
                    return source
        raise ModuleUnavailable("Creator photo is unavailable.")

    def artwork_facts(
        self,
        app: str,
        window: CardDecorationView,
        artwork: int,
        first: SessionState,
        fresh: Callable[[], SessionState],
    ) -> dict[str, object]:
        owner, service = first.owner_id, self.artwork_details
        if not first.authenticated or owner is None or service is None:
            raise ModuleUnavailable("Artwork details are unavailable.")

        def binding(viewer: SessionState) -> tuple[CardTarget, str]:
            if not viewer.authenticated or viewer.owner_id != owner:
                raise ModuleUnavailable("Artwork details are unavailable.")
            targets, media, _, approved = self._gallery_decorations_scope(
                app, window, (artwork,), viewer
            )
            if len(targets) != 1 or not media:
                raise ModuleUnavailable("Artwork details are unavailable.")
            return targets[0], approved

        with self.lock:
            target, approval = binding(first)
            initial_audience, _ = self._audience(first)
        cached = initial_audience.known(artwork) if initial_audience is not None else None

        def allowed() -> bool:
            viewer = fresh()
            with self.lock:
                try:
                    return binding(viewer) == (target, approval)
                except ModuleUnavailable:
                    return False

        def policy(viewer: SessionState, facts: ArtworkFacts) -> Audience | None:
            if binding(viewer) != (target, approval):
                raise ModuleUnavailable("Artwork details are unavailable.")
            ratings = self.settings.read().core.preview_ratings
            if facts.rating not in {LEVELS[rating] for rating in ratings}:
                if self.content is not None:
                    try:
                        self.content.accept_rating(owner, artwork, facts.rating)
                    except ContentShape, OSError:
                        # Still deny this artwork. A disk failure must not release its preview.
                        pass
                raise FactsFiltered("This artwork is outside your current content controls.")
            audience, _ = self._audience(viewer)
            if audience is not None and not audience.allows(
                artwork, facts.creator, target[1], skip_tags=True
            ):
                raise FactsFiltered("This artwork is outside your current content controls.")
            return audience

        def check_before_tags(projected: ArtworkFacts) -> None:
            viewer = fresh()
            with self.lock:
                policy(viewer, projected)

        facts = service.read(owner, target, allowed, check_before_tags, cached)
        resolved = fresh()
        with self.lock:
            audience = policy(resolved, facts)
            if audience is not None:
                if cached is not None and audience.known(artwork) != cached:
                    raise FactsUnavailable("Artwork information changed. Try again.")
                if cached is None and facts.tags is not None:
                    verified = replace(facts.tags, observed=int(time.time()))
                    if self.content is not None and audience.rules is not None:
                        try:
                            self.content.accept_tags(
                                owner, audience.rules.generation, {artwork: verified}
                            )
                        except ContentShape as error:
                            raise FactsUnavailable(
                                "Artwork information changed. Try again."
                            ) from error
                        except OSError:
                            # A local storage error must not turn a valid read into an empty tag set.
                            pass
                    audience = replace(audience, evidence={**audience.evidence, artwork: verified})
                if not audience.allows(artwork, facts.creator, target[1]):
                    raise FactsFiltered("This artwork is outside your current content controls.")
        return facts.projection()

    def gallery_artwork(
        self,
        app: str,
        window: GalleryWindow,
        artwork: int | None,
        viewer: SessionState | None = None,
        *,
        navigation: GalleryNavigation | None = None,
        missing: frozenset[MissingArtwork] = frozenset(),
        creator: str | None = None,
    ) -> dict[str, object]:
        with self.lock:
            gallery, media = self._gallery_for(app)
            selected = gallery.artwork(
                self._scoped_window(window, viewer),
                self.settings.read().core.preview_ratings,
                artwork,
                media,
                navigation,
                missing,
                creator=creator,
            )
            if selected is None:
                raise ModuleUnavailable("Artwork is unavailable.")
            selected_id = selected.get("id")
            if (
                self.seen is not None
                and viewer is not None
                and viewer.owner_id is not None
                and self._has_seen(app, viewer)
                and isinstance(selected_id, int)
            ):
                selected["seenArtwork"] = selected_id in self.seen.artwork(
                    viewer.owner_id, [selected_id]
                )
            return selected

    def media_source(
        self,
        app: str,
        artwork: int,
        window: GalleryWindow | None = None,
        viewer: SessionState | None = None,
    ) -> tuple[str, str]:
        with self.lock:
            if not self._enabled(app):
                raise ModuleUnavailable("App media is unavailable.")
            package = self.packages[app]
            if "archive.media" not in package.permissions:
                raise ModuleUnavailable("App media is unavailable.")
            if window is not None:
                if (
                    self.archive_gallery is None
                    or "archive.gallery" not in package.permissions
                    or not any(b.kind == "gallery" and b.media for b in package.screen)
                ):
                    raise ModuleUnavailable("App media is unavailable.")
                located = self.archive_gallery.media(
                    self._scoped_window(window, viewer),
                    self.settings.read().core.preview_ratings,
                    artwork,
                )
                if located is None:
                    raise ModuleUnavailable("App media is unavailable.")
                return located
            maximum = max(
                (b.maximum for b in package.screen if b.kind == "archive" and b.media), default=0
            )
            for row in self._previews_for(maximum, viewer) if maximum else []:
                url, media = row.get("thumbnail"), row.get("media_type")
                if row["id"] == artwork and isinstance(url, str) and media in ("image", "video"):
                    return url, str(media)
            raise ModuleUnavailable("App media is unavailable.")

    def status(self, viewer: SessionState | None = None) -> dict[str, object]:
        with self.lock:
            safe = self.recovery.load().safe_mode
            community_ready = False
            if viewer is not None:
                try:
                    self._community_package("community")
                    self._community_owner(viewer)
                    community_ready = True
                except ModuleUnavailable, CommunityError:
                    pass
            return {
                "safeMode": safe,
                "communityReady": community_ready,
                "optional": [
                    {
                        "id": spec.id,
                        "name": spec.name,
                        "summary": spec.summary,
                        "version": spec.version,
                        "permissions": spec.permissions,
                        "enabled": spec.id in self.active and not safe and self.policy(spec.id),
                        "blocked": not self.policy(spec.id),
                    }
                    for spec in self.packages.values()
                ],
                "rejected": self.rejected,
            }

    def screen(self, app: str, viewer: SessionState | None = None) -> dict[str, object]:
        with self.lock:
            if not self._enabled(app):
                raise ModuleUnavailable("App is unavailable.")
            package = self.packages[app]
            snapshot = self.settings.read()
            preferences = snapshot.modules.get(app, {})
            audience, _ = self._audience(viewer)
            receipt = (
                self.jobs.read().get(app)
                if package.job is not None
                and (
                    audience is None
                    or (
                        audience.rules is None and not audience.required and not audience.exclusions
                    )
                )
                else None
            )
            blocks = []
            for block in package.screen:
                rendered = block.model_dump(mode="json")
                if block.kind == "gallery":
                    rendered["seen_tracking"] = block.seen_tracking and self._has_seen(app, viewer)
                    rendered["build"] = (
                        self.gallery_builder_ready
                        and block.build
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.owner_id is not None
                    )
                if block.kind in ("gallery", "history", "community"):
                    rendered["collection_actions"] = (
                        block.collection_actions and self.collections is not None
                    )
                    rendered["hide_artist"] = block.hide_artist and self.artist_hiding is not None
                if block.kind in ("gallery", "history", "community"):
                    rendered["artwork_details"] = (
                        block.media
                        and self.artwork_details is not None
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.owner_id is not None
                    )
                    rendered["card_metadata"] = (
                        self.card_metadata is not None
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.owner_id is not None
                    )
                if block.kind in ("gallery", "history"):
                    rendered["social_actions"] = (
                        block.social_actions
                        and self.actions is not None
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.social_write
                    )
                if block.kind == "community":
                    rendered["reaction_writes"] = (
                        block.reaction_writes
                        and self.actions is not None
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.social_write
                        and viewer.cloud == "online"
                    )
                    rendered["follow_writes"] = (
                        block.follow_writes
                        and self.actions is not None
                        and viewer is not None
                        and viewer.authenticated
                        and viewer.social_write
                        and viewer.cloud == "online"
                    )
                if block.kind == "archive":
                    # Do not pass media URLs or unknown classifications into an extension screen.
                    rendered["cards"] = [
                        {
                            "id": row["id"],
                            "creator": row["creator"],
                            "media_type": row["media_type"],
                            "hasMedia": block.media and isinstance(row.get("thumbnail"), str),
                        }
                        for row in self._previews_for(block.maximum, viewer)
                    ]
                elif block.kind == "capability":
                    rendered["resolved"] = next(
                        (
                            peer.id
                            for peer in self.packages.values()
                            if peer.id != app
                            and block.target in peer.capabilities
                            and self._enabled(peer.id)
                        ),
                        None,
                    )
                blocks.append(rendered)
            return {
                "name": package.name,
                "theme": package.theme,
                "screen": blocks,
                **(
                    {"coreProfileTools": True}
                    if any(block.kind == "profile" for block in package.screen)
                    and official_manifest(package)
                    else {}
                ),
                "compact": preferences.get("compact") is True,
                "settingsAllowed": "settings.write" in package.permissions,
                "jobSummary": receipt.count
                if receipt
                and receipt.revision == snapshot.revision
                and receipt.digest == self._approval(package)
                else None,
                "recentEvent": next(
                    (
                        topic
                        for sender, topic in reversed(self.events)
                        if sender != app
                        and topic in package.subscriptions
                        and self._enabled(sender)
                    ),
                    None,
                ),
            }

    def apply(self, command: ModuleCommand) -> None:
        import json

        with self.lock:
            package = self.packages.get(command.app)
            if package is None:
                raise ModuleUnavailable("App is unavailable.")
            if command.op in ("enable", "disable"):
                if command.op == "enable" and (
                    set(command.permissions) != set(package.permissions)
                    or self.recovery.load().safe_mode
                    or not self.policy(package.id)
                ):
                    raise ModuleUnavailable("App permissions must be approved outside Safe Mode.")
                active = set(self.active)
                if command.op == "enable":
                    active.add(package.id)
                else:
                    active.discard(package.id)
                state = {name: self._approval(self.packages[name]) for name in sorted(active)}
                atomic_write(self.activation, json.dumps(state, separators=(",", ":")))
                self.active = active
                return
            if not self._enabled(package.id):
                raise ModuleUnavailable("App is unavailable.")
            if command.op == "settings":
                if command.compact is None or "settings.write" not in package.permissions:
                    raise ModuleUnavailable("App settings permission denied.")
                revision = self.settings.read().revision
                self.settings.update_module(package.id, revision, {"compact": command.compact})
                return
            if (
                "events.publish" not in package.permissions
                or not command.topic
                or not any(
                    item.kind == "event" and item.topic == command.topic for item in package.screen
                )
            ):
                raise ModuleUnavailable("App event permission denied.")
            now = time.monotonic()
            if now - self.event_at.get(package.id, -10.0) < 1.0:
                raise ModuleUnavailable("App event rate exceeded.")
            self.event_at[package.id] = now
            self.events.append((package.id, command.topic))
