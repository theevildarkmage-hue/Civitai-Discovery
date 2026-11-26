"""Loopback-only health surface for the foundation phase."""

from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

WEB = Path(__file__).with_name("web")


def create_app(web: Path = WEB) -> FastAPI:
    if not (web / "index.html").is_file() or not (web / "assets").is_dir():
        raise RuntimeError("Build the browser shell with npm run build before starting Discovery.")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # The foundation cannot be operated as a LAN service. P2 defines the proxy boundary.
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or hosts[0].partition(":")[0] not in {"localhost", "127.0.0.1"}:
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        )
        return response

    @app.get("/healthz", response_class=JSONResponse)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=FileResponse)
    async def home() -> FileResponse:
        return FileResponse(web / "index.html", media_type="text/html")

    return app


def main() -> None:
    uvicorn.run(create_app(), host="127.0.0.1", port=8907, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
