"""Credential-free, bounded media delivery for selected app archive cards."""

import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from .archive import approved_preview
from .listing_posters import ListingPosterHints
from .media_availability import MediaAvailability

MAX_COVER = 256 * 1024
MAX_RANGE = 2 * 1024 * 1024
MAX_ASSET = 32 * 1024 * 1024
MAX_FULL = 8 * 1024 * 1024
REQUEST_RANGE = re.compile(r"bytes=(\d{1,9})-(\d{0,9})", re.ASCII)
CONTENT_RANGE = re.compile(r"bytes (\d{1,9})-(\d{1,9})/(\d{1,9})", re.ASCII)
IMAGES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
VIDEOS = {"video/mp4", "video/webm"}
ORIGINAL_PHOTO = re.compile(
    r"(https://image\.civitai\.com/[\w-]{1,160}/[\w-]{1,160})/original=true/"
    r"([\w.-]{1,500}\.(?:jpg|jpeg|png|webp|avif|gif))",
    re.ASCII | re.IGNORECASE,
)
ORIGINAL_VIDEO = re.compile(
    r"(https://image\.civitai\.com/[\w-]{1,160}/[\w-]{1,160})/original=true/"
    r"([\w.-]{1,500}\.(?:mp4|webm))",
    re.ASCII | re.IGNORECASE,
)


class MediaError(RuntimeError):
    def __init__(
        self,
        status: int,
        *,
        upstream_missing: bool = False,
        cover_retry_ms: int | None = None,
    ):
        self.status = status
        self.upstream_missing = upstream_missing
        self.cover_retry_ms = cover_retry_ms
        super().__init__("App media unavailable.")


@dataclass(frozen=True)
class MediaResult:
    status: int
    mime: str
    body: bytes
    range: str | None


def generated_photo_cover(source: str) -> str | None:
    """Derive the v3 photo variant only from a stored, validated original."""
    if approved_preview(source) != source:
        return None
    if match := ORIGINAL_PHOTO.fullmatch(source):
        return approved_preview(f"{match[1]}/width=768/{match[2]}")
    return None


def generated_video_poster(source: str) -> str | None:
    """Apply the v3 still transform only to a canonical first-party original."""
    if approved_preview(source) != source:
        return None
    if match := ORIGINAL_VIDEO.fullmatch(source):
        return approved_preview(f"{match[1]}/anim=false,transcode=true,width=768/{match[2]}")
    return None


def media_signature(mime: str, data: bytes) -> bool:
    if mime == "video/mp4":
        return len(data) >= 12 and data[4:8] == b"ftyp"
    if mime == "video/webm":
        return data.startswith(b"\x1a\x45\xdf\xa3")
    if mime == "image/webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if mime == "image/avif":
        return data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis")
    return (
        (mime == "image/jpeg" and data.startswith(b"\xff\xd8\xff"))
        or (mime == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
        or (mime == "image/gif" and data.startswith((b"GIF87a", b"GIF89a")))
    )


def clip_range(raw: str | None, kind: str) -> tuple[int, int] | None:
    if raw is None:
        return None
    match = REQUEST_RANGE.fullmatch(raw)
    if kind != "video" or not match:
        raise MediaError(416)
    start = int(match[1])
    end = int(match[2]) if match[2] else start + MAX_RANGE - 1
    if not 0 <= start <= end or start >= MAX_ASSET:
        raise MediaError(416)
    return start, min(end, start + MAX_RANGE - 1, MAX_ASSET - 1)


class MediaRelay:
    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        *,
        poster_hints: ListingPosterHints | None = None,
    ):
        self.transport = transport
        self.clock = clock
        self.availability = MediaAvailability(clock)
        self.poster_hints = poster_hints
        self.admission = threading.Lock()
        self.active: set[str] = set()
        self.cover_active = False
        self.cover_starts: list[float] = []
        self.starts: dict[str, list[float]] = {}

    def read(
        self, app: str, source: str, kind: str, header: str | None, cover: bool = False
    ) -> MediaResult:
        if approved_preview(source) != source or kind not in ("image", "video"):
            raise MediaError(404)
        if cover:
            if kind != "image" or header is not None:
                raise MediaError(416)
            return self._cover(source)
        requested = clip_range(header, kind)
        with self.admission:
            now = self.clock()
            self.starts = {
                key: [stamp for stamp in stamps if now - stamp < 10]
                for key, stamps in self.starts.items()
                if stamps and now - stamps[-1] < 10
            }
            stamps = self.starts.setdefault(app, [])
            if app in self.active or len(self.active) + self.cover_active >= 2 or len(stamps) >= 12:
                raise MediaError(429)
            stamps.append(now)
            self.active.add(app)
        try:
            return self._fetch(source, kind, requested)
        finally:
            with self.admission:
                self.active.remove(app)

    def _cover(self, source: str) -> MediaResult:
        with self.admission:
            now = self.clock()
            self.cover_starts = [stamp for stamp in self.cover_starts if now - stamp < 10]
            if len(self.cover_starts) >= 12:
                wait = math.ceil((self.cover_starts[0] + 10 - now) * 1000) + 25
                raise MediaError(429, cover_retry_ms=max(100, min(wait, 10_025)))
            if self.cover_active or len(self.active) >= 2:
                raise MediaError(429, cover_retry_ms=350)
            self.cover_starts.append(now)
            self.cover_active = True
        try:
            return self._fetch(source, "image", None, cover=True)
        finally:
            with self.admission:
                self.cover_active = False

    def _fetch(
        self, source: str, kind: str, requested: tuple[int, int] | None, *, cover: bool = False
    ) -> MediaResult:
        allowed = VIDEOS if kind == "video" else IMAGES
        headers = {"Accept": ", ".join(sorted(allowed)), "Accept-Encoding": "identity"}
        if requested is not None:
            headers["Range"] = f"bytes={requested[0]}-{requested[1]}"
        try:
            with (
                httpx.Client(
                    timeout=5,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.transport,
                ) as client,
                client.stream("GET", source, headers=headers) as response,
            ):
                if response.status_code in (404, 410):
                    raise MediaError(404, upstream_missing=True)
                if response.status_code == 416:
                    raise MediaError(416)
                if (
                    response.status_code not in (200, 206)
                    or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise MediaError(502)
                mime = response.headers.get("Content-Type", "").split(";", 1)[0].lower().strip()
                if mime not in allowed:
                    raise MediaError(415)
                cap, offset, expected, returned = (
                    (MAX_FULL if kind == "video" else MAX_RANGE),
                    0,
                    None,
                    None,
                )
                if cover:
                    cap = MAX_COVER
                if response.status_code == 206:
                    returned = response.headers.get("Content-Range")
                    part = CONTENT_RANGE.fullmatch(returned or "")
                    if requested is None or part is None:
                        raise MediaError(502)
                    start, end, total = (int(value) for value in part.groups())
                    if (
                        not start == requested[0] <= end <= requested[1]
                        or not end < total <= MAX_ASSET
                    ):
                        raise MediaError(502)
                    cap, offset, expected = MAX_RANGE, start, end - start + 1
                raw_size = response.headers.get("Content-Length")
                if raw_size is not None:
                    if re.fullmatch(r"\d{1,12}", raw_size, re.ASCII) is None:
                        raise MediaError(502)
                    if int(raw_size) > cap:
                        raise MediaError(413)
                    if expected is not None and int(raw_size) != expected:
                        raise MediaError(502)
                    expected = int(raw_size)
                body = bytearray()
                deadline = time.monotonic() + 10
                for chunk in response.iter_bytes(chunk_size=32_768):
                    if time.monotonic() >= deadline:
                        raise MediaError(502)
                    if len(body) + len(chunk) > cap:
                        raise MediaError(413)
                    body.extend(chunk)
                result = bytes(body)
                if not result or (expected is not None and expected != len(result)):
                    raise MediaError(502)
                if offset == 0 and not media_signature(mime, result):
                    raise MediaError(415)
                return MediaResult(response.status_code, mime, result, returned)
        except httpx.HTTPError:
            raise MediaError(502) from None
