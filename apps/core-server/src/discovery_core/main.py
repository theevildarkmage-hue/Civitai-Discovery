"""Trusted local server composition and command-line entry point."""

import argparse
import hashlib
import sqlite3
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.routing import Match

from .account_avatar import AccountAvatar
from .action_transport import ActionWire
from .app_catalog import AppCatalog
from .app_packages import PackageAction, PackageManager
from .archive import CHICAGO, LEVELS, ArchiveError
from .archive_duplicates import DuplicateReport
from .archive_gallery import MAX_OFFSET, ArchiveGallery, GalleryMediaType, GalleryWindow, Segment
from .archive_integrity import (
    ArchiveIntegrity,
    IntegrityCommand,
    IntegrityReport,
    IntegritySelection,
)
from .artist_hiding import ArtistGrantRequired, ArtistHiding
from .artwork_collections import ArtworkCollections, CollectionGrantRequired, CollectionSelection
from .artwork_facts import ArtworkDetailService, FactsFiltered, FactsUnavailable
from .card_metadata import MAX_ARTWORKS, CardMetadata
from .catalog_wire import CatalogWire
from .community import PRESENTATION_CAP, Community, CommunityCommand, NoticeMedia
from .community_wire import CommunityArtwork, CommunityError, CommunityWire
from .comparison_baseline import ComparisonBaseline
from .content_mirror import ContentMirror
from .core_release import CoreReleaseError
from .core_update_config import configured_updates
from .core_update_stage import InstallIdentity
from .core_updates import CoreUpdates
from .data_http import DataAction, DataServices, register_data
from .diagnostics import Diagnostics
from .follower_counts import FollowerCounts
from .gallery_actions import ActionCommand, ActionRejected, ActionUncertain, GalleryActions
from .gallery_build import BuildBusy, BuildScope, GalleryBuilder
from .gallery_build_plan import BuildCommand, BuildSelection
from .gallery_build_plan import Coverage as BuildCoverage
from .gallery_seen import MAX_MARK, SeenStore
from .identity import SessionState
from .identity_http import (
    CALLBACK_PATH,
    LEGACY_CALLBACK,
    LEGACY_CLIENT_ID,
    BrowserIdentity,
    legacy_callback_listener,
    make_identity,
    make_offline_enrollment_preview,
)
from .legacy_archive_source import LegacySourceError
from .legacy_cache import CacheCommand, LegacyCacheTransfer
from .legacy_migration import LegacyCommand, LegacyConflict
from .legacy_preferences import LegacyPreferenceTransfer, PreferenceCommand
from .legacy_seen import LegacySeenTransfer, SeenCommand
from .managed_readiness import ReadyServer, managed_build
from .media_availability import MediaScope
from .module_contracts import ModuleCommand, PersonalView
from .module_media import (
    MediaError,
    MediaRelay,
    MediaResult,
    generated_photo_cover,
    generated_video_poster,
)
from .modules import (
    CardDecorationView,
    CardMenuView,
    GalleryOutdated,
    ModuleRegistry,
    ModuleUnavailable,
)
from .network import NetworkPolicy, validate_port
from .package_format import PackageError
from .profile_features import ProfileFeatures
from .recommendation_tags import RecommendationTags
from .recommendations import PlanView, Recommendations
from .snapshots import (
    RecoverySnapshots,
    RestoreUnavailable,
    clear_abandoned_archive_staging,
    preflight_archive,
)
from .social_gateway import SocialError, SocialGateway
from .social_snapshots import SocialSnapshots
from .state import (
    BootReceiptDamaged,
    CorePreferences,
    CoreSettingsUpdate,
    Recovery,
    SettingsConflict,
    SettingsStore,
    installation_lock,
)
from .time_machine import HistoryConflict, HistoryCreatorUnavailable, TimeMachine
from .time_machine_jobs import TimeMachineJobs
from .vault import VaultError

WEB = Path(__file__).with_name("web")
PUBLIC_ROUTES = frozenset(
    {
        ("GET", "/"),
        ("GET", "/healthz"),
        ("GET", "/api/bootstrap"),
        ("GET", CALLBACK_PATH),
        ("POST", "/api/auth/start"),
        ("POST", "/api/auth/logout"),
    }
)
MAX_SETTINGS_BYTES = 4096


ModelQuery = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=200)]] | None,
    Query(max_length=20),
]


class HideConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    confirmed: bool


class GalleryDisplayUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    media: GalleryMediaType
    if_missing: bool = False


class SeenUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    artworks: tuple[Annotated[int, Field(gt=0, le=2**53 - 1)], ...] = Field(
        min_length=1,
        max_length=MAX_MARK,
    )
    reading_scope: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None


class HistoryUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["prepare", "stop", "import", "seen"]
    artworks: tuple[Annotated[int, Field(gt=0, le=2**53 - 1)], ...] = Field(
        default=(),
        max_length=MAX_MARK,
    )
    reading_scope: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None


def session_reading_scope(owner: int) -> str:
    return hashlib.blake2s(str(owner).encode(), person=b"CAD4read", digest_size=16).hexdigest()


def ensure_reading_scope(viewer: SessionState, scope: str | None) -> None:
    if scope is not None and (
        viewer.owner_id is None or session_reading_scope(viewer.owner_id) != scope
    ):
        raise HTTPException(
            status_code=409,
            detail={"code": "account-changed", "message": "The active account changed."},
        )


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["import", "stop-import", "analyze", "stop-analysis", "schedule", "follow"]
    creator: int | None = Field(default=None, gt=0, le=2**53 - 1)
    desired: bool | None = None


class LocalDiscoveryReset(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    confirmation: Literal["delete-local-discovery"]


def signed_out(_: Request) -> bool:
    return False


@dataclass(frozen=True)
class LocalServices:
    settings: SettingsStore
    recovery: Recovery
    diagnostics: Diagnostics
    network: NetworkPolicy
    authorize: Callable[[Request], bool | SessionState] = signed_out
    identity: BrowserIdentity | None = None
    data: DataServices | None = None
    modules: ModuleRegistry | None = None
    media: MediaRelay | None = None
    packages: PackageManager | None = None
    content: ContentMirror | None = None
    account_avatar: AccountAvatar | None = None
    settings_recovery: bool = False
    optional_storage_unavailable: bool = False
    archive_recovery: RecoverySnapshots | None = None
    close_server: Callable[[], None] | None = None
    legacy_viewing: LegacySeenTransfer | None = None
    legacy_preferences: LegacyPreferenceTransfer | None = None
    legacy_caches: LegacyCacheTransfer | None = None
    managed_build: InstallIdentity | None = None
    core_updates: CoreUpdates | None = None

    @classmethod
    def from_root(cls, root: Path, network: NetworkPolicy) -> LocalServices:
        return cls(
            SettingsStore(root / "settings.json"),
            Recovery(root / "boot-state.json"),
            Diagnostics(root),
            network,
        )


def gallery_media_scope(viewer: SessionState, app: str, window: GalleryWindow) -> MediaScope:
    return MediaScope(
        viewer.owner_id,
        app,
        (window.day, window.segment, window.selected_models, window.media_type),
    )


def card_menu_view(
    surface: Literal["gallery", "history", "community"],
    day: date | None,
    segment: Segment,
    model: ModelQuery,
    media_filter: GalleryMediaType,
) -> CardMenuView:
    if surface == "gallery" and day is not None:
        return GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
    if (
        surface != "gallery"
        and day is None
        and segment == "all"
        and model is None
        and media_filter == "all"
    ):
        return surface
    raise HTTPException(status_code=404, detail="This artwork action is unavailable.")


def card_decoration_view(
    day: date | None,
    segment: Segment,
    model: ModelQuery,
    media_filter: GalleryMediaType,
    history: bool,
    community: bool,
) -> CardDecorationView:
    if sum((day is not None, history, community)) != 1 or (
        day is None and (segment != "all" or model is not None or media_filter != "all")
    ):
        raise ModuleUnavailable("Invalid card decoration scope.")
    if day is not None:
        return GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
    return "community" if community else None


def create_app(services: LocalServices, web: Path = WEB) -> FastAPI:
    if not (web / "index.html").is_file() or not (web / "assets").is_dir():
        raise RuntimeError("Build the browser shell with npm run build before starting Discovery.")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")
    asset_mount = app.routes[-1]
    if services.identity:
        identity = services.identity.identity
        if services.data is not None:
            services.data.authority_epoch = lambda: identity.collection_epoch
            services.data.snapshots.proof = identity.vault.archive_proof
        if services.archive_recovery is not None:
            services.archive_recovery.proof = identity.vault.archive_proof
        services.identity.register(
            app, callback=services.identity.identity.provider.redirect_uri != LEGACY_CALLBACK
        )
    if services.data:
        register_data(
            app,
            services.data,
            bounded_json,
            diagnostics=services.diagnostics,
            current_owner=(lambda request: validated_session(request).owner_id)
            if services.identity
            else None,
        )
        if services.modules is not None:
            services.data.configure_gallery_builder(services.modules.build_allowed)
            services.modules.gallery_builder_ready = True
    else:

        @app.get("/api/capture")
        def capture_unavailable() -> dict[str, bool]:
            return {"available": False}

    @app.exception_handler(RequestValidationError)
    async def malformed_request(_request: Request, _error: RequestValidationError) -> Response:
        # Framework validation may embed the submitted value or exception context.
        return JSONResponse({"detail": "The request contains invalid values."}, status_code=422)

    def validated_session(request: Request) -> SessionState:
        if services.identity:
            return services.identity.state(request)
        authorized = services.authorize(request)
        return SessionState(authorized) if isinstance(authorized, bool) else authorized

    recovery_archive = services.archive_recovery
    if recovery_archive is not None and services.data is None:

        @app.get("/api/data")
        def recovery_backups(request: Request) -> dict[str, object]:
            if request.state.discovery_viewer.owner_id is None:
                raise HTTPException(status_code=403, detail="Verified archive ownership required.")
            return recovery_archive.status()

        @app.put("/api/data")
        async def restore_recovery_archive(request: Request) -> dict[str, bool]:
            owner = request.state.discovery_viewer.owner_id
            if owner is None:
                raise HTTPException(status_code=403, detail="Verified archive ownership required.")
            try:
                action = DataAction.model_validate_json(await bounded_json(request))
            except ValidationError:
                raise HTTPException(status_code=422, detail="Select a local backup.") from None
            if action.action != "restore" or not action.name or not action.confirmation:
                raise HTTPException(status_code=409, detail="Confirm a local backup to restore.")

            def allowed() -> bool:
                current = validated_session(request)
                return current.authenticated and current.owner_id == owner

            try:
                await run_in_threadpool(
                    recovery_archive.restore, action.name, action.confirmation, allowed, owner
                )
            except RestoreUnavailable:
                raise HTTPException(
                    status_code=503, detail="The damaged archive could not be safely replaced."
                ) from None
            except ArchiveError:
                raise HTTPException(
                    status_code=409, detail="Backup verification or recovery confirmation failed."
                ) from None
            return {"restored": True, "restartRequired": True}

    async def session(request: Request) -> SessionState:
        return await run_in_threadpool(validated_session, request)

    def public_request(request: Request) -> bool:
        method, path = request.method, request.url.path
        if (method, path) in PUBLIC_ROUTES:
            return True
        if method not in ("GET", "HEAD"):
            return False
        if path.startswith("/assets/"):
            # Grant only the mounted static server, not a new handler sharing its path prefix.
            for route in app.routes:
                if route.matches(request.scope)[0] == Match.FULL:
                    return route is asset_mount
        # Preserve 404 for deliberately disabled documentation endpoints, not for
        # a handler that someone later adds at one of those names.
        if path in ("/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"):
            return not any(route.matches(request.scope)[0] != Match.NONE for route in app.routes)
        return False

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        hosts = request.headers.getlist("host")
        origins = request.headers.getlist("origin")
        if (
            len(hosts) != 1
            or hosts[0].lower() not in services.network.hosts
            or (services.network.mode == "tls" and request.url.scheme != "https")
            or (
                request.headers.get("sec-fetch-site") == "cross-site"
                and not (request.method == "GET" and request.url.path in {"/", CALLBACK_PATH})
            )
        ):
            response: Response = JSONResponse({"error": "Network request denied."}, status_code=403)
        elif request.method not in {"GET", "HEAD", "OPTIONS"} and (
            len(origins) != 1
            or origins[0] not in services.network.origins
            or origins[0]
            != (
                ("http://" if services.network.mode == "loopback" else "https://")
                + hosts[0].lower()
            )
        ):
            response = JSONResponse({"error": "Request origin denied."}, status_code=403)
        elif not public_request(request):
            viewer = await session(request)
            request.state.discovery_viewer = viewer
            if not viewer.authenticated:
                issue: dict[str, object] = {"error": "Sign-in required."}
                recovery = viewer.recovery_session and (
                    request.url.path == "/api/app-gallery-actions"
                    or request.url.path == "/api/app-profile"
                    and "reading_scope" in request.query_params
                )
                if recovery and viewer.blocked == "civitai-unavailable":
                    issue["detail"] = {
                        "code": "civitai-unavailable",
                        "message": "Civitai could not verify this session just now. Account changes are unavailable.",
                    }
                elif recovery and viewer.blocked == "verification-required":
                    issue["detail"] = {
                        "code": "verification-required",
                        "message": "Your verification expired or was revoked. Sign in again.",
                    }
                response = JSONResponse(issue, status_code=401)
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if (
            len(hosts) == 1
            and hosts[0].lower() in services.network.hosts
            and (
                services.network.mode == "proxy"
                or services.network.mode == "tls"
                and request.url.scheme == "https"
            )
        ):
            response.headers["Strict-Transport-Security"] = "max-age=86400"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self'; media-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        )
        return response

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=FileResponse)
    async def home(request: Request) -> Response:
        if (
            services.identity is not None
            and services.identity.identity.provider.redirect_uri == LEGACY_CALLBACK
            and request.url.hostname == "127.0.0.1"
        ):
            return RedirectResponse(services.identity.app_origin + "/", status_code=307)
        return FileResponse(web / "index.html", media_type="text/html")

    @app.get("/api/bootstrap")
    async def bootstrap(request: Request) -> dict[str, object]:
        current = await session(request)
        result: dict[str, object] = {
            "authenticated": current.authenticated,
            "identityConfigured": services.identity is not None,
            "cloud": current.cloud,
            "blocked": current.blocked,
        }
        if services.settings_recovery:
            result["settingsRecovery"] = True
        if services.optional_storage_unavailable:
            result["optionalStorageUnavailable"] = True
        if services.archive_recovery is not None:
            result["archiveRecovery"] = True
        if services.managed_build is not None:
            result["build"] = {
                "version": services.managed_build.version,
                "channel": services.managed_build.channel,
            }
        if current.authenticated and current.owner_id is not None:
            # Browser-local preference namespace, not an authentication capability.
            result["readingScope"] = session_reading_scope(current.owner_id)
            result["account"] = {
                "name": current.owner_name,
                "avatar": services.account_avatar is not None,
            }
            if (
                services.close_server is not None
                and services.network.mode == "loopback"
                and not services.settings_recovery
            ):
                result["canCloseLocalApp"] = True
                result["canUpdateCore"] = services.core_updates is not None
        return result

    @app.put("/api/local-shutdown")
    async def close_local_app(request: Request) -> Response:
        viewer: SessionState = request.state.discovery_viewer
        handler = services.close_server
        if (
            handler is None
            or services.network.mode != "loopback"
            or viewer.owner_id is None
            or services.settings_recovery
        ):
            raise HTTPException(status_code=404, detail="Local app close is unavailable.")
        try:
            LocalShutdown.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(status_code=422, detail="Confirm before closing.") from None
        return JSONResponse({"closing": True}, background=BackgroundTask(handler))

    def installation_updates(request: Request) -> CoreUpdates:
        viewer: SessionState = request.state.discovery_viewer
        updater = services.core_updates
        if (
            updater is None
            or services.close_server is None
            or services.network.mode != "loopback"
            or viewer.owner_id is None
            or services.settings_recovery
        ):
            raise HTTPException(
                status_code=404, detail="Managed application updates are unavailable."
            )
        return updater

    @app.get("/api/core-update")
    async def core_update_status(request: Request) -> dict[str, object]:
        updater = installation_updates(request)
        try:
            return await run_in_threadpool(updater.status)
        except CoreReleaseError:
            raise HTTPException(
                status_code=503, detail="The local release state is unavailable."
            ) from None

    @app.put("/api/core-update")
    async def core_update_action(request: Request) -> Response:
        updater = installation_updates(request)
        try:
            change = CoreUpdateAction.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Choose an application update action."
            ) from None
        try:
            if change.action == "apply":
                if change.confirmation != "restart-and-apply" or services.close_server is None:
                    raise CoreReleaseError("install-confirmation")
                await run_in_threadpool(updater.apply)
                return JSONResponse(
                    {"restarting": True}, background=BackgroundTask(services.close_server)
                )
            if change.confirmation is not None:
                raise CoreReleaseError("install-confirmation")
            if change.action == "check":
                started = await run_in_threadpool(updater.check, explicit=True)
            else:
                started = await run_in_threadpool(updater.stage)
            if not started:
                raise CoreReleaseError("install-unavailable")
            return JSONResponse({"started": True}, status_code=202)
        except OSError, CoreReleaseError:
            raise HTTPException(
                status_code=409, detail="That application update action is unavailable."
            ) from None

    @app.get("/api/account/avatar")
    async def account_avatar(request: Request) -> Response:
        owner = request.state.discovery_viewer.owner_id
        if services.account_avatar is None or owner is None:
            return Response(status_code=204)
        image = await run_in_threadpool(services.account_avatar.read, owner)
        viewer = await session(request)
        if not viewer.authenticated or viewer.owner_id != owner:
            raise HTTPException(status_code=401, detail="Sign-in required.")
        if image is None:
            return Response(status_code=204)
        return Response(
            image.body,
            media_type=image.mime,
            headers={"Cross-Origin-Resource-Policy": "same-origin"},
        )

    @app.get("/api/settings")
    def get_settings() -> dict[str, object]:
        try:
            snapshot = services.settings.read()
        except OSError, ValidationError:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "settings-read-unavailable",
                    "message": "Local settings could not be read. No changes were made.",
                },
            ) from None
        return {
            "revision": snapshot.revision,
            "values": snapshot.core.model_dump(mode="json"),
            "listenerMode": services.network.mode,
        }

    @app.get("/api/network-sharing")
    def network_sharing() -> dict[str, str | None]:
        return services.network.sharing()

    @app.put("/api/settings")
    async def update_settings(request: Request) -> dict[str, object]:
        try:
            body = await bounded_json(request)
            update = CoreSettingsUpdate.model_validate_json(body)
        except ValidationError as error:
            raise HTTPException(
                status_code=422,
                detail="Check the selected theme and content levels. Port must be 1024–65535 and cannot be 8765.",
            ) from error
        try:
            snapshot = await run_in_threadpool(services.settings.update_core, update)
        except SettingsConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except OSError, ValidationError:
            raise HTTPException(
                status_code=503,
                detail="Could not save local settings. Check the drive and try again.",
            ) from None
        await run_in_threadpool(services.diagnostics.append, "settings_saved")
        if services.data is not None:
            services.data.wake.set()
        return {
            "revision": snapshot.revision,
            "values": snapshot.core.model_dump(mode="json"),
            "listenerMode": services.network.mode,
        }

    @app.get("/api/apps")
    def apps(request: Request) -> dict[str, object]:
        if services.modules is not None:
            return {
                **services.modules.status(request.state.discovery_viewer),
                "packageManagement": services.packages is not None,
            }
        return {
            "optional": [],
            "safeMode": bool(services.archive_recovery)
            or services.optional_storage_unavailable
            or services.recovery.load().safe_mode,
        }

    @app.get("/api/packages")
    def package_listing() -> dict[str, object]:
        if services.packages is None:
            raise HTTPException(status_code=404, detail="Package management unavailable.")
        return services.packages.listing()

    @app.put("/api/packages")
    async def package_action(request: Request) -> dict[str, object]:
        if services.packages is None:
            raise HTTPException(status_code=404, detail="Package management unavailable.")
        try:
            command = PackageAction.model_validate_json(await bounded_json(request, limit=92_000))
            return await run_in_threadpool(services.packages.perform, command)
        except ValidationError:
            raise HTTPException(status_code=422, detail="Invalid package action.") from None
        except PackageError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except OSError:
            raise HTTPException(status_code=503, detail="Package storage is unavailable.") from None

    @app.put("/api/apps")
    async def apps_action(request: Request) -> dict[str, object]:
        registry = services.modules
        if registry is None:
            raise HTTPException(status_code=404, detail="App registry unavailable.")
        try:
            command = ModuleCommand.model_validate_json(await bounded_json(request))
            await run_in_threadpool(registry.apply, command)
        except ValidationError:
            raise HTTPException(status_code=422, detail="Invalid app command.") from None
        except ModuleUnavailable, SettingsConflict:
            raise HTTPException(
                status_code=409, detail="App is unavailable or the operation was not granted."
            ) from None
        return await run_in_threadpool(apps, request)

    @app.get("/api/app-screen")
    def app_screen(request: Request, app_id: str) -> dict[str, object]:
        if services.modules is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="App is unavailable.")
        try:
            return services.modules.screen(app_id, request.state.discovery_viewer)
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="App is unavailable.") from None

    @app.get("/api/app-gallery")
    def app_gallery(
        request: Request,
        app_id: str,
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
        view: PersonalView | None = None,
        generation: str | None = Query(default=None, pattern=r"^[a-f0-9]{32}$"),
        prefer_available: bool = False,
        preserve_order: bool = False,
        page_order: str | None = Query(default=None, pattern=r"^[a-f0-9]{32}$"),
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.")
        try:
            return registry.gallery(
                app_id,
                GalleryWindow(
                    day,
                    segment,
                    tuple(model or ()),
                    media_type=media_filter,
                    prefer_available=prefer_available and offset == 0 and generation is None,
                ),
                offset,
                view,
                request.state.discovery_viewer,
                generation,
                preserve_order,
                page_order,
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.") from None
        except GalleryOutdated:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "gallery-outdated",
                    "message": "The gallery changed. Start again on page one.",
                },
            ) from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid gallery window.") from None

    @app.api_route("/api/gallery-display", methods=["GET", "PUT"])
    async def gallery_display(
        request: Request,
        app_id: Annotated[str, Query(pattern=r"^[a-z][a-z0-9-]{2,39}$")],
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None:
            raise HTTPException(
                status_code=404, detail="Gallery display preference is unavailable."
            )
        try:
            update = (
                GalleryDisplayUpdate.model_validate_json(await bounded_json(request))
                if request.method == "PUT"
                else None
            )
            media, saved = await run_in_threadpool(
                registry.gallery_media_preference,
                app_id,
                update.media if update else None,
                if_missing=update.if_missing if update else False,
            )
            result: dict[str, object] = {"media": media, "saved": saved}
            if update is None and registry.official_gallery_display(app_id):
                settings = await run_in_threadpool(services.settings.read)
                if settings.gallery_viewed_default is not None:
                    result["viewedDefault"] = settings.gallery_viewed_default
            return result
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Gallery display preference is unavailable."
            ) from None
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Invalid gallery display preference."
            ) from None
        except OSError:
            raise HTTPException(
                status_code=503, detail="Gallery display preference could not be saved."
            ) from None

    @app.get("/api/app-gallery-calendar")
    def gallery_coverages(
        request: Request,
        app_id: Annotated[str, Query(max_length=40)],
        month: Annotated[str, Query(pattern=r"^\d{4}-\d{2}$")],
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.")
        try:
            return registry.calendar(
                app_id,
                date.fromisoformat(month + "-01"),
                request.state.discovery_viewer,
                fresh=lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.") from None
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Choose an available calendar month."
            ) from None
        except ArchiveError, sqlite3.Error, OSError:
            raise HTTPException(
                status_code=503, detail="Saved-day coverage is unavailable."
            ) from None

    def build_target(
        request: Request,
        app_id: str,
        choices: BuildSelection,
    ) -> tuple[GalleryBuilder, BuildScope]:
        data, registry = services.data, services.modules
        if data is None or registry is None or data.gallery_builder is None:
            raise HTTPException(status_code=404, detail="Gallery collection is unavailable.")
        try:
            live = validated_session(request)
            if live.owner_id != request.state.discovery_viewer.owner_id:
                raise ModuleUnavailable("Account changed.")
            scope = registry.build_scope(app_id, choices, live)
            return data.gallery_builder, scope
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Gallery collection is unavailable."
            ) from None

    @app.get("/api/app-gallery-build")
    def gallery_build_status(
        request: Request,
        app_id: Annotated[str, Query(max_length=40)],
        day: date,
        segment: Segment,
        coverage: BuildCoverage,
    ) -> dict[str, object]:
        choices = BuildSelection(day=day, segment=segment, coverage=coverage)
        builder, scope = build_target(request, app_id, choices)
        try:
            status = builder.status(scope)
            if build_target(request, app_id, choices)[1] != scope:
                raise HTTPException(status_code=404, detail="Gallery collection is unavailable.")
            return status
        except ValueError:
            raise HTTPException(status_code=422, detail="Choose a finished gallery day.") from None
        except ArchiveError, sqlite3.Error, OSError:
            raise HTTPException(
                status_code=503, detail="The build checkpoint is unavailable."
            ) from None

    @app.put("/api/app-gallery-build")
    async def gallery_build_command(
        request: Request,
        app_id: Annotated[str, Query(max_length=40)],
        day: date,
        segment: Segment,
        coverage: BuildCoverage,
    ) -> dict[str, object]:
        try:
            command = BuildCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(status_code=422, detail="Choose a valid build action.") from None

        def apply() -> dict[str, object]:
            choices = BuildSelection(day=day, segment=segment, coverage=coverage)
            builder, scope = build_target(request, app_id, choices)
            try:
                data = services.data
                if (
                    command.action in {"start", "continue", "rebuild"}
                    and data is not None
                    and data.legacy_migration is not None
                    and data.legacy_migration.running
                ):
                    raise BuildBusy(
                        "Stop or finish the archive import before building the selected gallery."
                    )
                result = builder.command(scope, command)
                if services.data is not None:
                    services.data.wake.set()
                return result
            except BuildBusy as error:
                raise HTTPException(status_code=409, detail=str(error)) from None
            except ValueError:
                raise HTTPException(
                    status_code=422, detail="Choose a finished gallery day."
                ) from None
            except ArchiveError, sqlite3.Error, OSError:
                raise HTTPException(
                    status_code=503, detail="The build checkpoint is unavailable."
                ) from None

        return await run_in_threadpool(apply)

    @app.get("/api/data/duplicates")
    def archive_duplicate_report(
        request: Request,
        day: date | None = None,
        segment: Segment = "all",
    ) -> DuplicateReport:
        data, registry = services.data, services.modules
        if data is None or registry is None:
            raise HTTPException(status_code=404, detail="Archive hash statistics are unavailable.")
        if (day is None and segment != "all") or (
            day is not None and not date(2000, 1, 1) <= day < datetime.now(CHICAGO).date()
        ):
            raise HTTPException(status_code=422, detail="Choose a finished Chicago calendar day.")
        try:
            return registry.duplicate_hashes(
                data.archive,
                GalleryWindow(day, segment) if day is not None else None,
                request.state.discovery_viewer,
                lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Archive hash statistics are unavailable."
            ) from None
        except ArchiveError, sqlite3.Error, OSError:
            raise HTTPException(
                status_code=503, detail="Archive hash statistics could not be read."
            ) from None

    def archive_repair_owner(request: Request) -> int:
        viewer = validated_session(request)
        owner = viewer.owner_id
        if (
            not viewer.authenticated
            or owner is None
            or owner != request.state.discovery_viewer.owner_id
        ):
            raise HTTPException(status_code=401, detail="Sign-in required.")
        return owner

    @app.get("/api/data/integrity")
    def archive_integrity_review(
        request: Request, day: date, segment: Segment = "all"
    ) -> IntegrityReport:
        data = services.data
        if data is None:
            raise HTTPException(status_code=404, detail="Archive maintenance is unavailable.")
        owner = archive_repair_owner(request)

        def allowed() -> bool:
            viewer = validated_session(request)
            return viewer.authenticated and viewer.owner_id == owner

        try:
            return ArchiveIntegrity(data.archive).check(IntegritySelection(day, segment), allowed)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except ArchiveError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except sqlite3.Error, OSError:
            raise HTTPException(
                status_code=503,
                detail="The archive could not be checked. Use a verified backup if the database is damaged.",
            ) from None

    @app.put("/api/data/integrity")
    async def archive_integrity_apply(request: Request) -> IntegrityReport:
        data = services.data
        if data is None:
            raise HTTPException(status_code=404, detail="Archive maintenance is unavailable.")
        try:
            command = IntegrityCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Confirm a specific archive period."
            ) from None

        if not command.confirmed:
            raise HTTPException(status_code=422, detail="Confirm a specific archive period.")

        def repair() -> IntegrityReport:
            owner = archive_repair_owner(request)
            if services.recovery.load().safe_mode:
                raise HTTPException(
                    status_code=409, detail="Archive repair is disabled in Safe Mode."
                )

            def allowed() -> bool:
                viewer = validated_session(request)
                return (
                    viewer.authenticated
                    and viewer.owner_id == owner
                    and not services.recovery.load().safe_mode
                )

            if (
                (data.legacy_migration is not None and data.legacy_migration.running)
                or (data.gallery_builder is not None and data.gallery_builder.running)
                or not data.collection.active.acquire(blocking=False)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Pause collection and finish any import before repairing the archive.",
                )
            try:
                return ArchiveIntegrity(data.archive).repair(
                    IntegritySelection(command.day, command.segment), allowed
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            except ArchiveError as error:
                raise HTTPException(status_code=409, detail=str(error)) from None
            except sqlite3.Error, OSError:
                raise HTTPException(
                    status_code=503,
                    detail="The archive could not be repaired. No changes were saved.",
                ) from None
            finally:
                data.collection.active.release()

        return await run_in_threadpool(repair)

    @app.get("/api/legacy-archive")
    def legacy_archive_status(request: Request) -> dict[str, object]:
        data = services.data
        if services.network.mode != "loopback" or data is None or data.legacy_migration is None:
            return {"available": False}
        viewer = validated_session(request)
        if (
            not viewer.authenticated
            or viewer.owner_id is None
            or viewer.owner_id != request.state.discovery_viewer.owner_id
        ):
            raise HTTPException(status_code=401, detail="Sign-in required.")
        return data.legacy_migration.status(viewer.owner_id)

    @app.get("/api/legacy-viewing")
    def legacy_viewing_status(request: Request) -> dict[str, object]:
        migration = services.legacy_viewing
        if migration is None or services.network.mode != "loopback" or services.settings_recovery:
            return {"available": False}
        viewer = request.state.discovery_viewer
        if viewer.owner_id is None:
            raise HTTPException(status_code=401, detail="Sign-in required.")
        return migration.status(viewer.owner_id)

    @app.get("/api/legacy-preferences")
    def legacy_preference_status(request: Request) -> dict[str, bool]:
        return {
            "available": bool(
                services.legacy_preferences
                and services.network.mode == "loopback"
                and not services.settings_recovery
                and request.state.discovery_viewer.owner_id is not None
            )
        }

    @app.put("/api/legacy-preferences")
    async def legacy_preference_action(request: Request) -> dict[str, object]:
        transfer = services.legacy_preferences
        if transfer is None or services.network.mode != "loopback" or services.settings_recovery:
            raise HTTPException(status_code=404, detail="No local v3 profile is configured.")
        owner = request.state.discovery_viewer.owner_id
        if owner is None:
            raise HTTPException(status_code=401, detail="Sign-in required.")
        try:
            command = PreferenceCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Choose a valid preference transfer action."
            ) from None

        def allowed() -> bool:
            live = validated_session(request)
            return (
                live.authenticated
                and live.owner_id == owner
                and not services.recovery.load().safe_mode
            )

        try:
            result = await run_in_threadpool(transfer.execute, owner, command, allowed)
        except (LegacySourceError, SettingsConflict) as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except OSError, sqlite3.Error, ValueError:
            raise HTTPException(
                status_code=503, detail="The preferences were not imported. Preview them again."
            ) from None
        if result.get("applied") and services.data is not None:
            services.data.wake.set()
        return result

    @app.get("/api/legacy-caches")
    def legacy_caches_status(request: Request) -> dict[str, bool]:
        return {
            "available": bool(
                services.legacy_caches
                and services.network.mode == "loopback"
                and not services.settings_recovery
                and request.state.discovery_viewer.owner_id is not None
            )
        }

    @app.put("/api/legacy-caches")
    async def legacy_cache_action(request: Request) -> dict[str, object]:
        transfer = services.legacy_caches
        if transfer is None or services.network.mode != "loopback" or services.settings_recovery:
            raise HTTPException(status_code=404, detail="No local v3 profile is configured.")
        owner = request.state.discovery_viewer.owner_id
        if owner is None:
            raise HTTPException(status_code=401, detail="Sign-in required.")
        try:
            command = CacheCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Choose a valid cache transfer action."
            ) from None

        def allowed() -> bool:
            live = validated_session(request)
            return (
                live.authenticated
                and live.owner_id == owner
                and not services.recovery.load().safe_mode
            )

        try:
            return await run_in_threadpool(transfer.execute, owner, command, allowed)
        except LegacySourceError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except OSError, sqlite3.Error, ValueError:
            raise HTTPException(
                status_code=503,
                detail="That cache was not imported. Preview the local profile again.",
            ) from None

    @app.put("/api/legacy-viewing")
    async def legacy_viewing_merge(request: Request) -> dict[str, object]:
        migration = services.legacy_viewing
        if migration is None or services.network.mode != "loopback" or services.settings_recovery:
            raise HTTPException(status_code=404, detail="No local v3 profile is configured.")
        owner = request.state.discovery_viewer.owner_id
        if owner is None:
            raise HTTPException(status_code=401, detail="Sign-in required.")
        try:
            change = SeenCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Choose a valid viewing history action."
            ) from None

        def allowed() -> bool:
            current = validated_session(request)
            return (
                current.authenticated
                and current.owner_id == owner
                and not services.recovery.load().safe_mode
            )

        try:
            return await run_in_threadpool(migration.execute, owner, change, allowed)
        except LegacySourceError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except sqlite3.Error, OSError, ValueError:
            raise HTTPException(
                status_code=503,
                detail="The reading history was not imported. Prepare another preview.",
            ) from None

    @app.put("/api/legacy-archive")
    async def legacy_archive_action(request: Request) -> dict[str, object]:
        data = services.data
        if (
            services.network.mode != "loopback"
            or data is None
            or (migration := data.legacy_migration) is None
        ):
            raise HTTPException(status_code=404, detail="No local legacy archive is configured.")
        try:
            command = LegacyCommand.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Choose a valid archive import action."
            ) from None

        def apply() -> dict[str, object]:
            viewer = validated_session(request)
            owner = viewer.owner_id
            if (
                not viewer.authenticated
                or owner is None
                or owner != request.state.discovery_viewer.owner_id
            ):
                raise HTTPException(status_code=401, detail="Sign-in required.")

            def allowed() -> bool:
                live = validated_session(request)
                return (
                    live.authenticated
                    and live.owner_id == owner
                    and not services.recovery.load().safe_mode
                )

            try:
                if (
                    command.action == "migrate"
                    and data.gallery_builder is not None
                    and data.gallery_builder.running
                ):
                    raise LegacyConflict(
                        "Finish the selected gallery build before importing an archive."
                    )
                return migration.command(owner, command, allowed)
            except LegacyConflict as error:
                raise HTTPException(status_code=409, detail=str(error)) from None
            except LegacySourceError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            except ArchiveError, sqlite3.Error, OSError:
                raise HTTPException(
                    status_code=422, detail="The selected v3 archive could not be read."
                ) from None

        return await run_in_threadpool(apply)

    @app.get("/api/app-gallery-personal")
    def personal_gallery_status(request: Request, app_id: str) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Personal gallery is unavailable.")
        try:
            return registry.gallery_personal_status(app_id, request.state.discovery_viewer)
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Personal gallery is unavailable."
            ) from None

    @app.put("/api/app-gallery-personal")
    def refresh_personal_gallery(request: Request, app_id: str) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Personal gallery is unavailable.")
        try:
            return registry.refresh_gallery(app_id, request.state.discovery_viewer)
        except ModuleUnavailable, SocialError:
            raise HTTPException(
                status_code=404, detail="Personal gallery is unavailable."
            ) from None

    def control_summary(mirror: ContentMirror, owner: int) -> dict[str, object]:
        settings = services.settings.read().core
        return {
            "available": True,
            **mirror.status(owner),
            "switches": {
                "accounts": settings.apply_account_filters,
                "tags": settings.apply_tag_filters,
                "artwork": settings.apply_artwork_filters,
            },
        }

    @app.get("/api/content-controls")
    def content_controls(request: Request) -> dict[str, object]:
        viewer: SessionState = request.state.discovery_viewer
        if services.content is None or viewer.owner_id is None:
            return {"available": False}
        return control_summary(services.content, viewer.owner_id)

    @app.put("/api/content-controls")
    def import_content_controls(request: Request) -> dict[str, object]:
        viewer: SessionState = request.state.discovery_viewer
        mirror = services.content
        owner = viewer.owner_id
        if mirror is None or owner is None:
            raise HTTPException(status_code=404, detail="Content controls are unavailable.")

        def still_signed_in() -> bool:
            current = validated_session(request)
            return current.authenticated and current.owner_id == owner

        mirror.start(owner, "import", still_signed_in)
        return control_summary(mirror, owner)

    @app.put("/api/app-gallery-tags")
    def prepare_window_tags(
        request: Request,
        app_id: str,
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.")
        try:
            return registry.prepare_gallery_tags(
                app_id,
                GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter),
                request.state.discovery_viewer,
                lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="App gallery is unavailable.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid gallery window.") from None

    @app.api_route("/api/app-gallery-recommendation", methods=["GET", "PUT"])
    def prepare_app_gallery(
        request: Request,
        app_id: str,
        view: PlanView,
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Recommendations are unavailable.")
        try:
            window = GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
            if request.method == "GET":
                return registry.recommendation_status(
                    app_id, window, view, request.state.discovery_viewer
                )
            registry.prepare_gallery(
                app_id,
                window,
                view,
                request.state.discovery_viewer,
                fresh=lambda: validated_session(request),
            )
            return {"accepted": True}
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Recommendations are unavailable."
            ) from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid gallery window.") from None

    @app.api_route("/api/app-gallery-actions", methods=["GET", "PUT"])
    async def gallery_actions(
        request: Request,
        app_id: str,
        artwork: int,
        day: date | None = None,
        history: bool = False,
        community: bool = False,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        confirm_totals: bool = False,
        follow_control: bool = False,
        reading_scope: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40 or not 0 < artwork <= 2**53 - 1:
            raise HTTPException(status_code=404, detail="Account actions are unavailable.")
        viewer: SessionState = request.state.discovery_viewer
        ensure_reading_scope(viewer, reading_scope)
        command = None
        if request.method == "PUT":
            try:
                command = ActionCommand.model_validate_json(await bounded_json(request))
            except ValidationError:
                raise HTTPException(status_code=422, detail="Invalid account action.") from None
        try:
            return await run_in_threadpool(
                registry.gallery_action,
                app_id,
                card_decoration_view(day, segment, model, media_filter, history, community),
                artwork,
                viewer,
                command,
                fresh=lambda: validated_session(request),
                confirm_totals=confirm_totals,
                follow_control=follow_control,
            )
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Account actions are unavailable."
            ) from None
        except ActionRejected as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except ActionUncertain:
            raise HTTPException(
                status_code=503, detail="Could not confirm the result. Reload account actions."
            ) from None
        except SocialError:
            raise HTTPException(
                status_code=503, detail="Account state could not be read."
            ) from None

    @app.api_route("/api/app-artwork-collections", methods=["GET", "PUT"])
    async def artwork_collections(
        request: Request,
        app_id: str,
        artwork: Annotated[int, Query(gt=0, le=2**53 - 1)],
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        surface: Literal["gallery", "history", "community"] = "gallery",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Artwork collections are unavailable.")
        selection = None
        if request.method == "PUT":
            try:
                selection = CollectionSelection.model_validate_json(
                    await bounded_json(request)
                ).collection
            except ValidationError:
                raise HTTPException(status_code=422, detail="Choose a valid collection.") from None
        try:
            return await run_in_threadpool(
                registry.gallery_collections,
                app_id,
                artwork,
                card_menu_view(surface, day, segment, model, media_filter),
                request.state.discovery_viewer,
                lambda: validated_session(request),
                selection,
            )
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Artwork collections are unavailable."
            ) from None
        except CollectionGrantRequired as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except ActionRejected as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except ActionUncertain as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        except SocialError:
            raise HTTPException(
                status_code=503, detail="Civitai collections could not be read."
            ) from None

    @app.put("/api/app-hide-artist")
    async def gallery_hide_artist(
        request: Request,
        app_id: str,
        artwork: Annotated[int, Query(gt=0, le=2**53 - 1)],
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        surface: Literal["gallery", "history", "community"] = "gallery",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Hiding artists is unavailable.")
        try:
            confirmed = HideConfirmation.model_validate_json(await bounded_json(request)).confirmed
        except ValidationError:
            raise HTTPException(status_code=422, detail="Confirm the hide action.") from None
        if not confirmed:
            raise HTTPException(status_code=422, detail="Confirm the hide action.")
        try:
            return await run_in_threadpool(
                registry.gallery_hide_artist,
                app_id,
                artwork,
                card_menu_view(surface, day, segment, model, media_filter),
                request.state.discovery_viewer,
                lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Hiding artists is unavailable.") from None
        except ArtistGrantRequired as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except ActionRejected as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except ActionUncertain as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    @app.get("/api/app-gallery-decorations")
    async def gallery_decorations(
        request: Request,
        app_id: str,
        artwork: Annotated[
            list[Annotated[int, Field(gt=0, le=2**53 - 1)]],
            Query(min_length=1, max_length=MAX_ARTWORKS),
        ],
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        history: bool = False,
        community: bool = False,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Card metadata is unavailable.")
        first = request.state.discovery_viewer
        try:
            window = card_decoration_view(day, segment, model, media_filter, history, community)
            rows, allowed = await run_in_threadpool(
                registry.gallery_decorations,
                app_id,
                window,
                tuple(dict.fromkeys(artwork)),
                first,
                lambda: validated_session(request),
            )
            viewer = await session(request)
            if not await run_in_threadpool(allowed, viewer):
                raise ModuleUnavailable("Card metadata is unavailable.")
            return {"cards": rows}
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Card metadata is unavailable.") from None

    @app.get("/api/app-artwork-facts")
    async def artwork_facts(
        request: Request,
        app_id: str,
        artwork: Annotated[int, Query(gt=0, le=2**53 - 1)],
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        history: bool = False,
        community: bool = False,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Artwork details are unavailable.")
        try:
            return await run_in_threadpool(
                registry.artwork_facts,
                app_id,
                card_decoration_view(day, segment, model, media_filter, history, community),
                artwork,
                request.state.discovery_viewer,
                lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Artwork details are unavailable."
            ) from None
        except FactsFiltered as error:
            raise HTTPException(
                status_code=404,
                detail={"code": "artwork-filtered", "message": str(error)},
            ) from None
        except FactsUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    @app.get("/api/app-gallery-avatar")
    async def gallery_avatar(
        request: Request,
        app_id: str,
        artwork: Annotated[int, Query(gt=0, le=2**53 - 1)],
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        history: bool = False,
        community: bool = False,
    ) -> Response:
        registry, relay = services.modules, services.media
        if registry is None or relay is None or len(app_id) > 40:
            return Response(status_code=204)
        first = request.state.discovery_viewer
        try:
            window = card_decoration_view(day, segment, model, media_filter, history, community)
            source = await run_in_threadpool(
                registry.gallery_creator_avatar, app_id, window, artwork, first
            )
            asset = await run_in_threadpool(relay.read, app_id, source, "image", None, True)
            viewer = await session(request)
            if (
                not viewer.authenticated
                or viewer.owner_id != first.owner_id
                or await run_in_threadpool(
                    registry.gallery_creator_avatar, app_id, window, artwork, viewer
                )
                != source
            ):
                return Response(status_code=204)
            return Response(
                asset.body,
                media_type=asset.mime,
                headers={"Cross-Origin-Resource-Policy": "same-origin"},
            )
        except ModuleUnavailable, MediaError:
            return Response(status_code=204)

    @app.put("/api/app-gallery-seen")
    async def gallery_seen(
        request: Request,
        app_id: str,
        day: date,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Gallery history is unavailable.")
        try:
            update = SeenUpdate.model_validate_json(await bounded_json(request))

            def mark() -> tuple[int, tuple[int, ...]]:
                viewer = validated_session(request)
                owner = viewer.owner_id
                if (
                    not viewer.authenticated
                    or owner is None
                    or owner != request.state.discovery_viewer.owner_id
                    or update.reading_scope is not None
                    and update.reading_scope != session_reading_scope(owner)
                ):
                    raise ModuleUnavailable("Gallery history is unavailable.")
                return registry.mark_gallery_seen(
                    app_id,
                    GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter),
                    update.artworks,
                    viewer,
                )

            saved, ids = await run_in_threadpool(mark)
            return {"marked": saved, "viewed": ids}
        except ValidationError:
            raise HTTPException(status_code=422, detail="Invalid gallery history update.") from None
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Gallery history is unavailable.") from None

    @app.api_route("/api/app-history", methods=["GET", "PUT"])
    async def app_history(
        request: Request,
        app_id: str,
        offset: int = Query(default=0, ge=0, le=12_000),
        search: str | None = Query(default=None, min_length=1, max_length=80),
        creator: int | None = Query(default=None, gt=0, le=2**53 - 1),
        after: int | None = Query(default=None, ge=0, le=2**53 - 1),
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Time Machine is unavailable.")
        command = None
        if request.method == "PUT":
            if search is not None:
                raise HTTPException(status_code=422, detail="Search is read-only.")
            try:
                command = HistoryUpdate.model_validate_json(await bounded_json(request))
            except ValidationError:
                raise HTTPException(
                    status_code=422, detail="Invalid Time Machine operation."
                ) from None
        try:
            viewer = request.state.discovery_viewer
            if (
                command
                and command.action == "seen"
                and command.reading_scope is not None
                and (
                    viewer.owner_id is None
                    or command.reading_scope != session_reading_scope(viewer.owner_id)
                )
            ):
                raise ModuleUnavailable("Time Machine is unavailable.")
            return await run_in_threadpool(
                registry.history,
                app_id,
                viewer,
                offset,
                command.action if command else "",
                command.artworks if command else (),
                search,
                creator,
                after,
                services.media.availability.known(MediaScope(viewer.owner_id, app_id, "history"))
                if services.media
                else frozenset(),
                fresh=lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Time Machine is unavailable.") from None
        except HistoryCreatorUnavailable:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "history-creator-unavailable",
                    "message": "Creator history is unavailable.",
                },
            ) from None
        except HistoryConflict, SocialError:
            raise HTTPException(status_code=409, detail="Time Machine data changed.") from None

    @app.put("/api/local-discovery-reset")
    async def local_discovery_reset(request: Request) -> dict[str, bool]:
        registry = services.modules
        if registry is None:
            raise HTTPException(status_code=404, detail="Local discovery data is unavailable.")
        try:
            LocalDiscoveryReset.model_validate_json(await bounded_json(request))
        except ValidationError:
            raise HTTPException(
                status_code=422, detail="Confirm the local data deletion."
            ) from None
        try:
            await run_in_threadpool(
                registry.erase_private_discovery,
                request.state.discovery_viewer,
                fresh=lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(
                status_code=404, detail="Local discovery data is unavailable."
            ) from None
        except OSError, sqlite3.Error, SocialError, ValueError:
            raise HTTPException(
                status_code=503, detail="Could not confirm the local data deletion."
            ) from None
        return {"deleted": True}

    @app.api_route("/api/app-profile", methods=["GET", "PUT"])
    async def app_profile(
        request: Request,
        app_id: str,
        follow_creator: int | None = Query(default=None, gt=0, le=2**53 - 1),
        reading_scope: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="My Profile is unavailable.")
        viewer: SessionState = request.state.discovery_viewer
        ensure_reading_scope(viewer, reading_scope)
        command = None
        if request.method == "PUT":
            if follow_creator is not None:
                raise HTTPException(status_code=422, detail="Invalid profile operation.")
            try:
                command = ProfileUpdate.model_validate_json(await bounded_json(request))
            except ValidationError:
                raise HTTPException(status_code=422, detail="Invalid profile operation.") from None
            if (command.action == "follow") != (command.creator is not None) or (
                command.action in {"follow", "schedule"}
            ) != (command.desired is not None):
                raise HTTPException(status_code=422, detail="Invalid profile operation.")
        try:
            return await run_in_threadpool(
                registry.profile,
                app_id,
                viewer,
                command.action if command else "follow-status" if follow_creator else "",
                command.creator if command else follow_creator,
                command.desired if command else None,
                fresh=lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="My Profile is unavailable.") from None
        except ActionRejected as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except SocialError, ActionUncertain:
            raise HTTPException(
                status_code=503, detail="Could not confirm the result. Refresh your profile."
            ) from None
        except OSError, sqlite3.Error:
            raise HTTPException(
                status_code=503, detail="Local profile storage is unavailable."
            ) from None

    @app.api_route("/api/app-community", methods=["GET", "PUT"])
    async def app_community(
        request: Request,
        app_id: str,
        cursor: str | None = Query(default=None, pattern=r"^[1-9][0-9]{0,15}$"),
        append: bool = False,
        notice: NoticeMedia | None = None,
        resume: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_-]{32}$")] = None,
        prepare: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_-]{32}$")] = None,
        progressive: bool = False,
        model: ModelQuery = None,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Community is unavailable.")
        command = None
        if (
            (append and cursor is None)
            or (model is not None and notice is None)
            or (notice is not None and (request.method != "GET" or cursor is not None or append))
            or (
                (prepare is not None or progressive)
                and (
                    request.method != "GET"
                    or cursor is not None
                    or notice is not None
                    or resume is not None
                    or append
                    or (prepare is not None and progressive)
                )
            )
            or (
                resume is not None
                and (request.method != "GET" or cursor is not None or notice is not None or append)
            )
        ):
            raise HTTPException(status_code=422, detail="Invalid Community operation.")
        if request.method == "PUT":
            if cursor is not None:
                raise HTTPException(status_code=422, detail="Invalid Community operation.")
            try:
                command = CommunityCommand.model_validate_json(await bounded_json(request))
            except ValidationError:
                raise HTTPException(
                    status_code=422, detail="Invalid Community operation."
                ) from None
        try:
            return await run_in_threadpool(
                registry.community_view,
                app_id,
                request.state.discovery_viewer,
                cursor,
                command,
                append=append,
                notice=notice,
                resume=resume,
                prepare=prepare,
                progressive=progressive,
                models=tuple(model or ()),
                fresh=lambda: validated_session(request),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Community is unavailable.") from None
        except CommunityError as error:
            return {"state": error.code}

    @app.get("/api/app-community-artwork")
    def app_community_artwork(
        request: Request,
        app_id: str,
        artwork: int | None = Query(default=None, gt=0, le=2**53 - 1),
        creator: int | None = Query(default=None, gt=0, le=2**53 - 1),
        step: Literal["newer", "older"] | None = None,
        position: int | None = Query(default=None, ge=1, le=PRESENTATION_CAP),
        media_filter: GalleryMediaType = "all",
        model: ModelQuery = None,
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="Community artwork is unavailable.")
        destination = step if step is not None else position
        if (
            destination is None
            or (step is not None and position is not None)
            or (artwork is None) == (creator is None)
            or (creator is not None and step is not None)
        ):
            raise HTTPException(status_code=422, detail="Invalid Community carousel operation.")
        try:
            viewer = request.state.discovery_viewer
            return registry.community_artwork(
                app_id,
                viewer,
                artwork,
                creator,
                destination,
                media_filter,
                services.media.availability.known(
                    MediaScope(viewer.owner_id, app_id, ("community", None))
                )
                if services.media
                else frozenset(),
                models=tuple(model or ()),
            )
        except ModuleUnavailable, CommunityError:
            raise HTTPException(
                status_code=404, detail="Community artwork is unavailable."
            ) from None

    @app.get("/api/app-gallery-artwork")
    def app_gallery_artwork(
        request: Request,
        app_id: str,
        day: date,
        artwork: int,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        step: Literal["newer", "older"] | None = None,
        position: int | None = Query(default=None, ge=1, le=1_000_000),
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40 or not 0 < artwork < 2**63:
            raise HTTPException(status_code=404, detail="Artwork is unavailable.")
        if step is not None and position is not None:
            raise HTTPException(status_code=422, detail="Choose one carousel navigation action.")
        try:
            window = GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
            viewer = request.state.discovery_viewer
            return registry.gallery_artwork(
                app_id,
                window,
                artwork,
                viewer,
                navigation=step if step is not None else position,
                missing=services.media.availability.known(
                    gallery_media_scope(viewer, app_id, window)
                )
                if services.media
                else frozenset(),
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Artwork is unavailable.") from None

    @app.get("/api/app-gallery-creator")
    def app_gallery_creator(
        request: Request,
        app_id: str,
        day: date,
        creator: Annotated[str, Query(min_length=1, max_length=200)],
        position: Annotated[int, Query(ge=1, le=1_000_000)],
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
    ) -> dict[str, object]:
        registry = services.modules
        if registry is None or len(app_id) > 40 or not creator.isprintable():
            raise HTTPException(status_code=404, detail="Artworks are unavailable.")
        window = GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
        viewer = request.state.discovery_viewer
        try:
            return registry.gallery_artwork(
                app_id,
                window,
                None,
                viewer,
                navigation=position,
                missing=services.media.availability.known(
                    gallery_media_scope(viewer, app_id, window)
                )
                if services.media
                else frozenset(),
                creator=creator,
            )
        except ModuleUnavailable:
            raise HTTPException(status_code=404, detail="Artworks are unavailable.") from None

    @app.get("/api/app-media")
    async def app_media(
        request: Request,
        app_id: str,
        artwork: int,
        day: date | None = None,
        segment: Segment = "all",
        model: ModelQuery = None,
        media_filter: GalleryMediaType = "all",
        cover: bool = False,
        original_cover: bool = False,
        poster: bool = False,
        history: bool = False,
        community: bool = False,
        intent: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{32}$"),
    ) -> Response:
        registry, relay = services.modules, services.media
        if registry is None or relay is None or not 0 < artwork < 2**63 or len(app_id) > 40:
            raise HTTPException(status_code=404, detail="App media is unavailable.")
        window = (
            GalleryWindow(day, segment, tuple(model or ()), media_type=media_filter)
            if day is not None
            else None
        )
        if (
            (
                not (history or community)
                and window is None
                and (cover or poster or model is not None or media_filter != "all")
            )
            or ((history or community) and (window or model or media_filter != "all"))
            or (community and history)
            or (original_cover and not cover)
            or (poster and cover)
            or (intent is not None and (not community or cover or poster))
        ):
            raise HTTPException(status_code=404, detail="App media is unavailable.")
        try:

            async def locate(viewer: SessionState) -> tuple[str, str]:
                if community:
                    return await run_in_threadpool(
                        registry.community_media, app_id, viewer, artwork, intent
                    )
                if history:
                    return await run_in_threadpool(registry.history_media, app_id, artwork, viewer)
                return await run_in_threadpool(
                    registry.media_source, app_id, artwork, window, viewer
                )

            initial = request.state.discovery_viewer
            source = await locate(initial)
            scope = (
                gallery_media_scope(initial, app_id, window)
                if window is not None
                else MediaScope(
                    initial.owner_id,
                    app_id,
                    "history" if history else ("community", intent) if community else "archive",
                )
            )
            target = (artwork, *source)
            ranges = request.headers.getlist("range")
            if len(ranges) > 1:
                raise MediaError(416)

            async def require_current() -> None:
                fresh = await session(request)
                if (
                    not fresh.authenticated
                    or fresh.owner_id != initial.owner_id
                    or await locate(fresh) != source
                ):
                    raise ModuleUnavailable("App media is unavailable.")

            if poster:
                if ranges:
                    raise MediaError(416)
                headers = {"Cross-Origin-Resource-Policy": "same-origin"}
                if source[1] != "video" or target in relay.availability.known(scope):
                    await require_current()
                    return Response(status_code=204, headers=headers)

                def hint() -> str | None:
                    if relay.poster_hints is None or initial.owner_id is None:
                        return None
                    ratings = frozenset(
                        LEVELS[level] for level in services.settings.read().core.preview_ratings
                    )
                    return relay.poster_hints.lookup(initial.owner_id, artwork, source[0], ratings)

                suggested = await run_in_threadpool(hint)
                generated = generated_video_poster(source[0])
                for still in dict.fromkeys((suggested, generated)):
                    if not still:
                        continue
                    try:
                        frame = await run_in_threadpool(
                            relay.read, app_id, still, "image", None, True
                        )
                    except MediaError as error:
                        # An optional still never establishes video absence.
                        await require_current()
                        if error.status == 429:
                            break
                        continue
                    await require_current()
                    if still != generated and await run_in_threadpool(hint) != still:
                        continue
                    return Response(
                        frame.body, status_code=200, media_type=frame.mime, headers=headers
                    )
                await require_current()
                return Response(status_code=204, headers=headers)

            async def load_media(address: str, bounded_cover: bool = cover) -> MediaResult:
                return await run_in_threadpool(
                    relay.read,
                    app_id,
                    address,
                    source[1],
                    ranges[0] if ranges else None,
                    bounded_cover,
                )

            def confirmed_missing() -> HTTPException:
                return HTTPException(
                    status_code=404,
                    detail="App media is unavailable.",
                    headers={"Server-Timing": "cad-missing-media"},
                )

            preview = generated_photo_cover(source[0]) if source[1] == "image" else None
            if original_cover and preview is None:
                raise ModuleUnavailable("App media is unavailable.")
            if target in relay.availability.known(scope):
                await require_current()
                raise confirmed_missing()
            chosen = preview if cover and not original_cover and preview else source[0]
            alternate = (
                (source[0] if chosen == preview else preview) if not original_cover else None
            )
            try:
                asset = await load_media(chosen)
            except MediaError as error:
                if alternate is None or not (
                    error.upstream_missing or cover and error.status == 415
                ):
                    if preview is None and error.upstream_missing:
                        await require_current()
                        relay.availability.remember(scope, target)
                        raise confirmed_missing() from None
                    raise
                await require_current()
                chosen = alternate
                try:
                    asset = await load_media(chosen, cover or chosen == preview)
                except MediaError as second:
                    if error.upstream_missing and second.upstream_missing:
                        await require_current()
                        relay.availability.remember(scope, target)
                        raise confirmed_missing() from None
                    raise
            await require_current()
        except ModuleUnavailable, CommunityError:
            raise HTTPException(status_code=404, detail="App media is unavailable.") from None
        except MediaError as error:
            retry_headers = (
                {"Server-Timing": f"cad-cover-wait;dur={error.cover_retry_ms}"}
                if cover and error.cover_retry_ms is not None
                else None
            )
            raise HTTPException(
                status_code=error.status, detail="App media is unavailable.", headers=retry_headers
            ) from None
        headers = {"Cross-Origin-Resource-Policy": "same-origin"}
        if cover and preview is not None and chosen == preview:
            # A same-origin decoder can identify a served variant without reading raw bytes twice.
            headers["Server-Timing"] = "cad-generated-cover"
        if asset.range:
            headers.update({"Content-Range": asset.range, "Accept-Ranges": "bytes"})
        return Response(
            asset.body, status_code=asset.status, media_type=asset.mime, headers=headers
        )

    @app.get("/api/diagnostics")
    def diagnostics() -> dict[str, object]:
        return {
            "events": services.diagnostics.export(),
            "safeMode": services.recovery.load().safe_mode
            or services.optional_storage_unavailable
            or bool(services.archive_recovery),
            "bootReceiptDamaged": services.recovery.damaged,
            "optionalStorageUnavailable": services.optional_storage_unavailable,
            "archiveRecovery": services.archive_recovery is not None,
            "listenerMode": services.network.mode,
        }

    @app.put("/api/recovery")
    async def change_safe_mode(request: Request) -> dict[str, bool]:
        from pydantic import TypeAdapter

        try:
            enabled = TypeAdapter(bool).validate_json(await bounded_json(request), strict=True)
        except ValidationError as error:
            raise HTTPException(status_code=422, detail="Safe Mode must be on or off.") from error
        if services.optional_storage_unavailable or services.archive_recovery is not None:
            raise HTTPException(
                status_code=409, detail="Recover local storage and restart Discovery."
            )
        try:
            await run_in_threadpool(services.recovery.set_safe_mode, enabled)
        except BootReceiptDamaged:
            raise HTTPException(
                status_code=409, detail="Repair the saved boot receipt and restart Discovery."
            ) from None
        await run_in_threadpool(
            services.diagnostics.append, "safe_mode_enabled" if enabled else "safe_mode_disabled"
        )
        return {"safeMode": enabled}

    return app


async def bounded_json(request: Request, *, limit: int = MAX_SETTINGS_BYTES) -> bytes:
    if request.headers.get("content-type", "").partition(";")[0].strip() != "application/json":
        raise HTTPException(status_code=415, detail="Expected JSON.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(status_code=413, detail="Request payload is too large.")
        body.extend(chunk)
    return bytes(body)


@dataclass(frozen=True)
class StartupSettings:
    port: int
    recovery: bool = False


def resolve_startup_settings(settings: SettingsStore, override: int | None) -> StartupSettings:
    try:
        saved = settings.read().core
    except OSError, ValidationError:
        return StartupSettings(override if override is not None else CorePreferences().port, True)
    return StartupSettings(override if override is not None else saved.port)


class LocalShutdown(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    confirmation: Literal["close-local-app"]


class CoreUpdateAction(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["check", "download", "apply"]
    confirmation: Literal["restart-and-apply"] | None = None


def build_local_server(
    services: LocalServices,
    port: int,
    *,
    cert: str | Path | None = None,
    key: str | Path | None = None,
    web: Path = WEB,
    windows_tray: bool = False,
) -> uvicorn.Server:
    def close() -> None:
        server.should_exit = True

    if services.network.mode == "loopback" and not services.settings_recovery:
        services = replace(services, close_server=close)
    config = uvicorn.Config(
        create_app(services, web),
        host=services.network.bind_host,
        port=port,
        proxy_headers=False,
        access_log=False,
        server_header=False,
        timeout_graceful_shutdown=8,
        ssl_certfile=cert,
        ssl_keyfile=key,
    )
    server: ReadyServer
    if windows_tray and sys.platform == "win32" and services.close_server is close:
        from .windows_tray import TrayServer

        server = TrayServer(config, f"http://127.0.0.1:{port}")
    else:
        server = ReadyServer(config)
    server.recovery_only = (
        services.settings_recovery
        or services.optional_storage_unavailable
        or services.archive_recovery is not None
    )
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".civitai-discovery")
    parser.add_argument(
        "--legacy-archive",
        type=Path,
        help="Select a read-only v3 SQLite source for the local Storage importer.",
    )
    parser.add_argument(
        "--legacy-profile",
        type=Path,
        help="Select a separate, read-only v3 profile for verified viewing history import.",
    )
    parser.add_argument("--port", type=int, help="Override the saved listener port.")
    parser.add_argument("--public-origin", help="Fixed HTTPS origin for LAN or reverse proxy.")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument("--safe-mode", action="store_true")
    parser.add_argument(
        "--windows-tray", action="store_true", help="Enable the optional Windows local tray."
    )
    parser.add_argument("--app-catalog", type=Path, help="Owner-signed catalog envelope.")
    parser.add_argument(
        "--app-catalog-url", help="Optional pinned Supabase public catalog function."
    )
    parser.add_argument("--app-catalog-key", type=Path, help="Pinned 32-byte Ed25519 public key.")
    parser.add_argument("--oauth-client", help="The registered Civitai OAuth public client ID.")
    parser.add_argument(
        "--oauth-redirect", help="The exact redirect registered for the OAuth client."
    )
    parser.add_argument("--discovery-edge", help="An approved Supabase identity function endpoint.")
    parser.add_argument("--vault-key-file", type=Path, help="Separate protected 32-byte key file.")
    parser.add_argument(
        "--oauth-development-offline",
        action="store_true",
        help="Use real Civitai OAuth in an isolated loopback preview without a Supabase connection.",
    )
    args = parser.parse_args()
    if args.windows_tray and (sys.platform != "win32" or args.public_origin):
        parser.error("The Windows tray is available only for the Windows loopback listener.")
    if args.windows_tray and args.port is not None and not 1 <= args.port <= 65535:
        parser.error("The Windows tray requires a fixed local port.")
    if (args.legacy_archive is not None or args.legacy_profile is not None) and args.public_origin:
        parser.error("A legacy source can only be selected on the local loopback listener.")
    if args.legacy_profile is not None:
        old, new = args.legacy_profile.resolve(), args.data_dir.resolve()
        if old.is_relative_to(new) or new.is_relative_to(old):
            parser.error("The v3 profile must remain separate from Discovery 4 data.")
    if (args.app_catalog and args.app_catalog_url) or (
        bool(args.app_catalog or args.app_catalog_url) != bool(args.app_catalog_key)
    ):
        parser.error("Catalog configuration requires one source and its public key.")
    if bool(args.tls_cert) != bool(args.tls_key) or (args.tls_cert and not args.public_origin):
        parser.error("Direct TLS requires both certificate and key, and --public-origin.")
    identity_options = (
        args.oauth_client,
        args.oauth_redirect,
        args.discovery_edge,
        args.vault_key_file,
    )
    if args.oauth_development_offline and (
        any(identity_options) or args.public_origin or args.app_catalog_url
    ):
        parser.error(
            "The offline enrollment preview requires loopback without hosted services or other OAuth configuration."
        )
    if any(identity_options) and not (
        args.discovery_edge
        and args.vault_key_file
        and (args.oauth_redirect or not args.public_origin)
    ):
        parser.error(
            "OAuth requires an approved Discovery Edge, a vault key file and an exact redirect for remote access."
        )
    with installation_lock(args.data_dir):
        startup = resolve_startup_settings(
            SettingsStore(args.data_dir / "settings.json"), args.port
        )
        if startup.recovery and args.public_origin:
            parser.error(
                "The saved settings cannot be read. Launch on loopback to recover locally."
            )
        port = startup.port
        try:
            validate_port(port)
            network = (
                NetworkPolicy.remote(args.public_origin, tls=bool(args.tls_cert), port=port)
                if args.public_origin
                else NetworkPolicy.loopback(port)
            )
        except ValueError as error:
            parser.error(str(error))
        services = LocalServices.from_root(args.data_dir, network)
        build = managed_build()
        updates = configured_updates(
            args.data_dir,
            services.settings,
            build if network.mode == "loopback" and not startup.recovery else None,
        )
        services = replace(services, managed_build=build, core_updates=updates)
        if startup.recovery:
            # Do not initialize OAuth, archives, modules or background jobs when
            # there is no usable saved policy. The damaged file stays untouched.
            build_local_server(replace(services, settings_recovery=True), port).run()
            return
        try:
            clear_abandoned_archive_staging(args.data_dir)
        except ArchiveError, OSError:
            services.diagnostics.append("archive_staging_cleanup_incomplete")
        browser = None
        if args.oauth_development_offline or args.discovery_edge:
            try:
                redirect = args.oauth_redirect or LEGACY_CALLBACK
                auth = (
                    make_offline_enrollment_preview(args.data_dir, network)
                    if args.oauth_development_offline
                    else make_identity(
                        args.data_dir,
                        args.vault_key_file,
                        args.oauth_client or LEGACY_CLIENT_ID,
                        redirect,
                        args.discovery_edge,
                        network,
                    )
                )
                origin = f"http://localhost:{port}" if redirect == LEGACY_CALLBACK else ""
                browser = BrowserIdentity(
                    auth, secure=network.mode != "loopback", app_origin=origin
                )
                auth.on_provider_verified = lambda: services.diagnostics.append(
                    "civitai_provider_verified"
                )
                services = replace(services, identity=browser)
            except (VaultError, ValueError) as error:
                parser.error(str(error))
        services.recovery.begin(force=args.safe_mode)
        services.diagnostics.append("startup")
        try:
            preflight_archive(args.data_dir / "archive.sqlite")
            data = DataServices(
                args.data_dir,
                services.settings,
                browser.identity.collection_credential if browser else lambda: None,
                legacy_archive=args.legacy_archive,
            )
        except ArchiveError, OSError, sqlite3.Error:
            services.diagnostics.append("archive_recovery_required")
            degraded = replace(
                services,
                core_updates=None,
                archive_recovery=RecoverySnapshots(args.data_dir),
            )
            with legacy_callback_listener(browser):
                build_local_server(degraded, port, cert=args.tls_cert, key=args.tls_key).run()
            services.recovery.finish()
            services.diagnostics.append("shutdown")
            return
        data.diagnostics = services.diagnostics
        social_wire = SocialGateway(data.credential)
        try:
            seen = SeenStore(args.data_dir / "gallery-seen.sqlite")
            social = SocialSnapshots(args.data_dir / "social-signals.json", social_wire)
            gallery = ArchiveGallery(data.archive)
            followers = FollowerCounts(args.data_dir / "creator-followers.sqlite")
            ranking_tags = None
            try:
                ranking_tags = RecommendationTags(args.data_dir / "recommendation-tags.sqlite")
            except OSError, sqlite3.Error, ValueError:
                services.diagnostics.append("recommendation_tag_cache_unavailable")
            profile = ProfileFeatures(social_wire, args.data_dir / "profile-uploads.sqlite")
            recommendations = Recommendations(
                gallery,
                social_wire,
                followers,
                tags=ranking_tags,
                history=profile.reacted_tags,
                uploads=profile.uploads,
                baseline=ComparisonBaseline(args.data_dir / "recommendation-baseline.sqlite"),
            )
            content = ContentMirror(args.data_dir, social_wire)
            history = TimeMachineJobs(
                TimeMachine(args.data_dir / "creator-history.sqlite"),
                social_wire,
                data.gateway,
                content,
            )
            social_identity = browser.identity if browser else None
            actions = GalleryActions(
                ActionWire(
                    lambda: (
                        social_identity.collection_credential(require_social=True)
                        if social_identity
                        else None
                    )
                )
            )
            modules = ModuleRegistry(
                args.data_dir,
                services.settings,
                services.recovery,
                lambda count: data.archive.previews(
                    services.settings.read().core.preview_ratings, limit=count
                ),
                gallery,
                social,
                recommendations,
                content=content,
                actions=actions,
                collections=ArtworkCollections(browser.identity.provider_credential)
                if browser
                else None,
                artist_hiding=ArtistHiding(
                    content,
                    lambda owner: (
                        social_identity.provider_credential(owner, "user_write")
                        if social_identity
                        else None
                    ),
                )
                if browser
                else None,
                card_metadata=CardMetadata(social_wire, followers) if browser else None,
                artwork_details=ArtworkDetailService(social_wire) if browser else None,
                seen=seen,
                time_machine=history,
                profile_features=profile,
                community=Community(
                    CommunityWire(browser.identity.edge, browser.identity.community_credential),
                    CommunityArtwork(data.credential),
                )
                if browser is not None and browser.identity.edge is not None
                else None,
                filtered_previews=lambda count, audience: data.archive.previews(
                    services.settings.read().core.preview_ratings,
                    limit=count,
                    permitted=audience.allows,
                ),
            )
        except OSError, sqlite3.Error, ValueError:
            # Leave the failed optional store intact. Normal core authorization,
            # diagnostics and the healthy archive remain available without apps.
            services.diagnostics.append("optional_local_store_unavailable")
            degraded = replace(
                services,
                data=data,
                core_updates=None,
                optional_storage_unavailable=True,
            )
            with (
                legacy_callback_listener(browser),
                data.running() if browser else nullcontext(),
            ):
                build_local_server(degraded, port, cert=args.tls_cert, key=args.tls_key).run()
            services.recovery.finish()
            services.diagnostics.append("shutdown")
            return
        catalog = None
        wire = None
        if args.app_catalog_key:
            try:
                with args.app_catalog_key.open("rb") as public_key:
                    catalog = AppCatalog(
                        args.app_catalog,
                        args.data_dir / "catalog-receipt.json",
                        public_key.read(33),
                    )
                if args.app_catalog_url:
                    wire = CatalogWire(args.app_catalog_url, catalog)
            except OSError, ValueError:
                parser.error("Could not read the pinned catalog verification key.")
        packages = PackageManager(args.data_dir, modules, catalog=catalog)

        def authorized() -> bool:
            return data.credential() is not None

        def authorize_owner() -> int | None:
            credential = data.credential()
            return credential[0] if credential is not None else None

        if wire is not None:
            data.catalog_tick = lambda: wire.refresh(authorized)
        data.package_tick = lambda now: packages.stage_updates(now, authorized)
        if social_identity is not None:
            data.module_tick = lambda now: modules.run_jobs(
                now, authorize_owner, social_identity.active_local_owner
            )
            profile_ready = time.monotonic() + 10

            def idle_profile_owner() -> int | None:
                if time.monotonic() < profile_ready or data.collection.active.locked():
                    return None
                return social_identity.active_local_owner()

            data.idle_tick = lambda: modules.schedule_profile(idle_profile_owner)
        media = MediaRelay(poster_hints=data.gateway.poster_hints)
        services = replace(
            services,
            data=data,
            modules=modules,
            media=media,
            account_avatar=AccountAvatar(social_wire, media) if browser else None,
            packages=packages,
            content=content,
            legacy_viewing=LegacySeenTransfer(args.legacy_profile / "taste.sqlite3", seen)
            if args.legacy_profile is not None
            else None,
            legacy_preferences=LegacyPreferenceTransfer(args.legacy_profile, services.settings)
            if args.legacy_profile is not None
            else None,
            legacy_caches=LegacyCacheTransfer(args.legacy_profile, followers, content)
            if args.legacy_profile is not None
            else None,
        )
        with (
            legacy_callback_listener(browser),
            data.running() if browser else nullcontext(),
            social.running(),
            recommendations.running(),
            content.lifecycle(),
            history.lifecycle(),
            profile.lifecycle(),
            updates.running() if updates is not None else nullcontext(),
        ):
            build_local_server(
                services, port, cert=args.tls_cert, key=args.tls_key, windows_tray=args.windows_tray
            ).run()
        services.recovery.finish()
        services.diagnostics.append("shutdown")


if __name__ == "__main__":
    main()
