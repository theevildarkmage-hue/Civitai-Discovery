"""Read one v3 archive day into an isolated demo. Never load product settings or credentials."""

import io
import json
import re
import sqlite3
import time
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx
from discovery_core.archive import (
    UPSERT,
    Archive,
    Artwork,
    CoverageError,
    approved_preview,
    unix_milliseconds,
)
from discovery_core.archive_gallery import visible_window
from PIL import Image, ImageOps, UnidentifiedImageError

TRANSFORM = re.compile(
    r"(?:anim|optimized|transcode)=(?:true|false)|(?:width|height|quality|skip)=[0-9]+"
)
STATS = ("likeCount", "heartCount", "laughCount", "cryCount")
MAX_SOURCE = 12 * 1024 * 1024
MAX_THUMB = 256 * 1024


def blob_target(raw: str) -> str | None:
    if not 0 < len(raw) < 2048 or any(c.isspace() or c == "\\" for c in raw):
        return None
    try:
        url = urlsplit(raw)
    except ValueError:
        return None
    path = unquote(url.path)
    if (
        url.scheme != "https"
        or url.netloc != "blobs-b2.civitai.com"
        or url.query
        or url.fragment
        or not path.startswith("/file/blobs-managed-public/")
        or any(part in {".", ".."} for part in path.split("/"))
        or any(ord(char) < 32 or char == "\\" for char in path)
    ):
        return None
    return raw


class PreviewMedia:
    """Developer-only adapter for public archived previews. Runtime relay remains unchanged."""

    def __init__(self, wire: httpx.HTTPTransport, sources: frozenset[str]):
        self.wire = wire
        self.sources = sources
        self.thumbs: OrderedDict[str, bytes] = OrderedDict()

    def read(self, request: httpx.Request) -> httpx.Response:
        source = str(request.url)
        if (
            source not in self.sources
            or request.method != "GET"
            or any(key in request.headers for key in ("cookie", "authorization"))
        ):
            return httpx.Response(404)
        image = request.headers.get("accept", "").startswith("image/")
        if image and (cached := self.thumbs.get(source)) is not None:
            self.thumbs.move_to_end(source)
            return httpx.Response(200, content=cached, headers={"Content-Type": "image/jpeg"})
        reply = self.wire.handle_request(request)
        if reply.status_code in (301, 302, 307, 308):
            target = blob_target(reply.headers.get("location", ""))
            reply.close()
            if not target:
                return httpx.Response(404)
            headers = {
                key: request.headers[key]
                for key in ("accept", "range", "accept-encoding")
                if key in request.headers
            }
            reply = self.wire.handle_request(
                httpx.Request("GET", target, headers=headers, extensions=request.extensions)
            )
        if not image or reply.status_code != 200:
            return reply
        try:
            data = bytearray()
            deadline = time.monotonic() + 7
            for part in reply.iter_raw(32_768):
                if len(data) + len(part) > MAX_SOURCE or time.monotonic() >= deadline:
                    return httpx.Response(413)
                data.extend(part)
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as original:
                if original.width * original.height > 22_000_000:
                    return httpx.Response(413)
                normalized = ImageOps.exif_transpose(original).convert("RGB")
                normalized.thumbnail((544, 720))
                encoded = io.BytesIO()
                normalized.save(encoded, format="JPEG", quality=73, optimize=True)
                body = encoded.getvalue()
            if not len(body) <= MAX_THUMB:
                return httpx.Response(413)
            self.thumbs[source] = body
            while len(self.thumbs) > 36:
                self.thumbs.popitem(last=False)
            return httpx.Response(200, content=body, headers={"Content-Type": "image/jpeg"})
        except UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError:
            return httpx.Response(415)
        finally:
            reply.close()


@dataclass(frozen=True)
class PreviewDay:
    row_count: int
    public_sources: frozenset[str]


def thumbnail(original: str, width: int = 512) -> str:
    """Adapt v3's width rule only for recognized unsigned CDN transformations."""
    parts = urlsplit(original)
    pieces = parts.path.rsplit("/", 2)
    if parts.query or parts.fragment or len(pieces) != 3:
        return original
    modifiers = pieces[-2].split(",")
    if not all(TRANSFORM.fullmatch(option) for option in modifiers):
        return original
    kept = [option for option in modifiers if not option.startswith(("width=", "height="))]
    pieces[-2] = ",".join([*kept, f"width={width}"])
    return urlunsplit(parts._replace(path="/".join(pieces)))


def numeric_pairs(raw: str) -> tuple[tuple[str, int], ...]:
    try:
        value = json.loads(raw)
    except TypeError, ValueError, RecursionError:
        return ()
    if not isinstance(value, dict):
        return ()
    return tuple(
        (key, count)
        for key in STATS
        if type(count := value.get(key)) is int and 0 <= count <= 2**31 - 1
    )


def seed_preview(source: Path, dest: Archive, day: date) -> PreviewDay:
    if source.resolve() == dest.path.resolve():
        raise ValueError("Use a separate destination for the preview.")
    start, end = visible_window(day, "all")
    sources: set[str] = set()
    inserted = 0
    with (
        closing(
            sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)
        ) as old,
        dest.write() as new,
    ):
        old.execute("PRAGMA query_only=ON")
        old.execute("BEGIN")
        rows = old.execute(
            """SELECT id, username, created_at, url, type, browsing_level, base_model, stats
            FROM images WHERE local_date=? AND browsing_level IN (1,2,4,8,16)""",
            (day.isoformat(),),
        )
        while batch := rows.fetchmany(2000):
            converted = []
            for ident, name, created, original, raw_kind, rating, model, raw_stats in batch:
                try:
                    stamp = unix_milliseconds(created)
                except CoverageError:
                    continue
                if not (start <= stamp < end and type(ident) is int and 0 < ident < 2**53):
                    continue
                if not isinstance(name, str) or not name.isprintable() or not 0 < len(name) <= 200:
                    continue
                kind: Literal["image", "video", "unknown"] = (
                    "video"
                    if raw_kind == "video"
                    else "image"
                    if raw_kind == "image"
                    else "unknown"
                )
                if kind == "unknown":
                    continue
                url = (
                    approved_preview(original)
                    if isinstance(original, str) and rating in (1, 2)
                    else None
                )
                if url and kind == "image":
                    url = thumbnail(url)
                if url:
                    sources.add(url)
                stats = numeric_pairs(raw_stats)
                converted.append(
                    Artwork(
                        ident,
                        stamp,
                        creator=name,
                        media_type=kind,
                        rating=rating,
                        thumbnail=url,
                        availability="available",
                        reactions=sum(count for _, count in stats),
                        base_model=model if isinstance(model, str) and len(model) <= 200 else None,
                        stats=stats,
                    ).columns("legacy-design-preview", int(time.time()))
                )
            new.executemany(UPSERT, converted)
            inserted += len(converted)
        if not inserted:
            raise ValueError("No eligible archive records were found on that date.")
    return PreviewDay(inserted, frozenset(sources))
