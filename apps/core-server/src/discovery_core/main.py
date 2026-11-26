"""Trusted local server composition and command-line entry point."""

import argparse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .diagnostics import Diagnostics
from .network import NetworkPolicy, validate_port
from .state import CoreSettingsUpdate, Recovery, SettingsConflict, SettingsStore, installation_lock

WEB = Path(__file__).with_name("web")
PRIVATE_ROUTES = ("/api/settings", "/api/apps", "/api/diagnostics", "/api/recovery")
MAX_SETTINGS_BYTES = 4096


def signed_out(_: Request) -> bool:
    return False


@dataclass(frozen=True)
class LocalServices:
    settings: SettingsStore
    recovery: Recovery
    diagnostics: Diagnostics
    network: NetworkPolicy
    authorize: Callable[[Request], bool] = signed_out

    @classmethod
    def from_root(cls, root: Path, network: NetworkPolicy) -> LocalServices:
        return cls(
            SettingsStore(root / "settings.json"),
            Recovery(root / "boot-state.json"),
            Diagnostics(root),
            network,
        )


def create_app(services: LocalServices, web: Path = WEB) -> FastAPI:
    if not (web / "index.html").is_file() or not (web / "assets").is_dir():
        raise RuntimeError("Build the browser shell with npm run build before starting Discovery.")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")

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
            or request.headers.get("sec-fetch-site") == "cross-site"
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
        elif request.url.path in PRIVATE_ROUTES and not services.authorize(request):
            response = JSONResponse({"error": "Sign-in required."}, status_code=401)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        )
        return response

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=FileResponse)
    async def home() -> FileResponse:
        return FileResponse(web / "index.html", media_type="text/html")

    @app.get("/api/bootstrap")
    async def bootstrap(request: Request) -> dict[str, bool]:
        return {"authenticated": services.authorize(request)}

    @app.get("/api/settings")
    def get_settings() -> dict[str, object]:
        snapshot = services.settings.read()
        return {
            "revision": snapshot.revision,
            "values": snapshot.core.model_dump(mode="json"),
            "listenerMode": services.network.mode,
        }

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
        await run_in_threadpool(services.diagnostics.append, "settings_saved")
        return {
            "revision": snapshot.revision,
            "values": snapshot.core.model_dump(mode="json"),
            "listenerMode": services.network.mode,
        }

    @app.get("/api/apps")
    def apps() -> dict[str, object]:
        return {"optional": [], "safeMode": services.recovery.load().safe_mode}

    @app.get("/api/diagnostics")
    def diagnostics() -> dict[str, object]:
        return {
            "events": services.diagnostics.export(),
            "safeMode": services.recovery.load().safe_mode,
            "listenerMode": services.network.mode,
        }

    @app.put("/api/recovery")
    async def change_safe_mode(request: Request) -> dict[str, bool]:
        from pydantic import TypeAdapter

        try:
            enabled = TypeAdapter(bool).validate_json(await bounded_json(request), strict=True)
        except ValidationError as error:
            raise HTTPException(status_code=422, detail="Safe Mode must be on or off.") from error
        await run_in_threadpool(services.recovery.set_safe_mode, enabled)
        await run_in_threadpool(
            services.diagnostics.append, "safe_mode_enabled" if enabled else "safe_mode_disabled"
        )
        return {"safeMode": enabled}

    return app


async def bounded_json(request: Request) -> bytes:
    if request.headers.get("content-type", "").partition(";")[0].strip() != "application/json":
        raise HTTPException(status_code=415, detail="Expected JSON.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_SETTINGS_BYTES:
            raise HTTPException(status_code=413, detail="Settings payload is too large.")
        body.extend(chunk)
    return bytes(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".civitai-discovery")
    parser.add_argument("--port", type=int, help="Override the saved listener port.")
    parser.add_argument("--public-origin", help="Fixed HTTPS origin for LAN or reverse proxy.")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument("--safe-mode", action="store_true")
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key) or (args.tls_cert and not args.public_origin):
        parser.error("Direct TLS requires both certificate and key, and --public-origin.")
    with installation_lock(args.data_dir):
        port = (
            args.port
            if args.port is not None
            else SettingsStore(args.data_dir / "settings.json").read().core.port
        )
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
        services.recovery.begin(force=args.safe_mode)
        services.diagnostics.append("startup")
        uvicorn.run(
            create_app(services),
            host=network.bind_host,
            port=port,
            proxy_headers=False,
            access_log=False,
            ssl_certfile=args.tls_cert,
            ssl_keyfile=args.tls_key,
        )
        services.recovery.finish()
        services.diagnostics.append("shutdown")


if __name__ == "__main__":
    main()
