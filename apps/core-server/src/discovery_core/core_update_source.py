"""Bounded sources selected by the launcher, not by browser requests."""

import re
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .core_release import MAX_RECEIPT, CoreAsset, CoreReleaseError

BLOCK = 64 * 1024
MANIFEST = "core-releases.json"
SOURCE_PATH = re.compile(r"(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63})*/?")
ASSET_NAME = re.compile(r"civitai-discovery-[A-Za-z0-9.-]{1,99}\.zip")


def checked_asset_name(asset: CoreAsset) -> str:
    if ASSET_NAME.fullmatch(asset.name) is None:
        raise CoreReleaseError("asset-identity")
    return asset.name


class LocalReleaseSource:
    def __init__(self, root: Path) -> None:
        self.root = root

    @contextmanager
    def _read(self, name: str, limit: int) -> Iterator[Iterator[bytes]]:
        target = self.root / name
        if self.root.is_symlink() or self.root.is_junction():
            raise CoreReleaseError("release-source")
        meta = target.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > limit:
            raise CoreReleaseError("release-source")
        with target.open("rb") as file:
            yield _bounded_bytes(iter(lambda: file.read(BLOCK), b""), limit, 90)

    def manifest(self) -> bytes:
        with self._read(MANIFEST, MAX_RECEIPT) as body:
            return b"".join(body)

    @contextmanager
    def asset(self, asset: CoreAsset) -> Iterator[Iterator[bytes]]:
        with self._read(checked_asset_name(asset), asset.size) as stream:
            yield stream


class HttpsReleaseSource:
    def __init__(self, base: str, transport: httpx.BaseTransport | None = None) -> None:
        try:
            parsed = urlsplit(base)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port == 0
                or parsed.query
                or parsed.fragment
                or SOURCE_PATH.fullmatch(parsed.path) is None
                or parsed.geturl() != base
            ):
                raise CoreReleaseError("release-source")
        except ValueError:
            raise CoreReleaseError("release-source") from None
        self.base = base.rstrip("/")
        self.transport = transport

    @contextmanager
    def _read(self, name: str, limit: int, deadline: float) -> Iterator[Iterator[bytes]]:
        started = time.monotonic()
        try:
            with (
                httpx.Client(
                    timeout=httpx.Timeout(connect=4, read=4, write=4, pool=2),
                    trust_env=False,
                    follow_redirects=False,
                    transport=self.transport,
                    headers={"Accept-Encoding": "identity"},
                ) as client,
                client.stream("GET", f"{self.base}/{name}") as response,
            ):
                if response.status_code != 200 or response.headers.get("content-encoding") not in (
                    None,
                    "identity",
                ):
                    raise CoreReleaseError("release-source")
                count = response.headers.get("content-length")
                if count is not None and (
                    len(count) > 12
                    or not count.isascii()
                    or not count.isdigit()
                    or int(count) > limit
                ):
                    raise CoreReleaseError("release-size")
                remaining = deadline - (time.monotonic() - started)
                # HTTPX may already have a buffered body when a transport delivers a small response.
                blocks = (response.content,) if response.is_stream_consumed else response.iter_raw()
                yield _bounded_bytes(iter(blocks), limit, remaining)
        except httpx.HTTPError:
            raise CoreReleaseError("release-source") from None

    def manifest(self) -> bytes:
        with self._read(MANIFEST, MAX_RECEIPT, 12) as body:
            return b"".join(body)

    @contextmanager
    def asset(self, asset: CoreAsset) -> Iterator[Iterator[bytes]]:
        with self._read(checked_asset_name(asset), asset.size, 90) as stream:
            yield stream


def _bounded_bytes(blocks: Iterator[bytes], limit: int, budget: float) -> Iterator[bytes]:
    cutoff = time.monotonic() + budget
    total = 0
    if budget <= 0:
        raise CoreReleaseError("release-time")
    for block in blocks:
        if time.monotonic() >= cutoff:
            raise CoreReleaseError("release-time")
        total += len(block)
        if total > limit:
            raise CoreReleaseError("release-size")
        yield block
    if time.monotonic() >= cutoff:
        raise CoreReleaseError("release-time")
