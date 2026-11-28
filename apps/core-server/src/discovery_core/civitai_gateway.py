"""Approved Civitai listing operations with bounded, account-scoped access."""

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from math import isfinite
from typing import Literal

import httpx

from .archive import (
    LEVELS,
    MAX_PAGE,
    Artwork,
    CoverageError,
    Feed,
    approved_preview,
    canonical_receipt,
    unix_milliseconds,
)
from .listing_evidence import REACTION_KEYS, observed_counts, observed_hash, observed_model
from .listing_posters import RATING_MASK, ListingPosterHints

ENDPOINT = "https://civitai.red/api/v1/images"
MAX_BYTES = 2 * 1024 * 1024


class GatewayError(RuntimeError):
    def __init__(self, label: str, retry_in: float = 0, *, terminal: bool = False) -> None:
        super().__init__(label)
        self.label = label
        self.retry_in = retry_in
        self.terminal = terminal


def retry_after(value: str | None, now: float) -> float:
    if value is None or len(value) > 128:
        return 0
    try:
        seconds = float(value)
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            seconds = stamp.timestamp() - now
        except ValueError, TypeError, OverflowError:
            return 0
    return min(7 * 86400, max(0, seconds)) if isfinite(seconds) else 0


@dataclass(frozen=True)
class Page:
    rows: tuple[Artwork, ...]
    cursor: str | None
    covered: bool = True


def bounded_int(value: object, *, zero: bool = False) -> int | None:
    if type(value) is int and (0 if zero else 1) <= value <= 9_007_199_254_740_991:
        return value
    return None


def bounded_text(value: object, limit: int) -> str | None:
    if isinstance(value, str) and value.isprintable() and 0 < len(value) <= limit:
        return value
    return None


def normalize(raw: object) -> Artwork:
    if not isinstance(raw, dict) or (art_id := bounded_int(raw.get("id"))) is None:
        raise CoverageError("image-identifier")
    rating = bounded_int(raw.get("browsingLevel"))
    supplied_level = raw.get("nsfwLevel")
    if rating not in LEVELS.values() or (type(supplied_level) is int and supplied_level != rating):
        rating = None
    raw_type = raw.get("type")
    media: Literal["image", "video", "unknown"] = (
        "image" if raw_type == "image" else "video" if raw_type == "video" else "unknown"
    )
    unavailable = (
        raw.get("unavailable") is True
        or ("availability" in raw and raw["availability"] != "Public")
        or ("ingestion" in raw and raw["ingestion"] != "Scanned")
        or raw.get("needsReview") is not None
        or bool(raw.get("blockedFor"))
    )
    source = approved_preview(bounded_text(raw.get("url"), 2048))
    name = bounded_text(raw.get("username"), 200)
    creator = bounded_int(raw.get("userId"))
    if isinstance(embedded := raw.get("user"), dict):
        account = bounded_text(embedded.get("username"), 200)
        account_id = bounded_int(embedded.get("id"))
        if (
            (name and account and name.casefold() != account.casefold())
            or (creator and account_id and creator != account_id)
            or embedded.get("deletedAt")
        ):
            name, creator = None, None
        else:
            name, creator = account or name, account_id or creator
    measures = observed_counts(raw.get("stats"), accrued=False)
    versions = raw.get("modelVersionIds")
    if not isinstance(versions, list):
        versions = [raw.get("modelVersionId")]
    return Artwork(
        art_id,
        unix_milliseconds(raw.get("createdAt")),
        name,
        creator,
        bounded_int(raw.get("postId")),
        media,
        rating,
        source,
        "unavailable" if unavailable else "available" if source else "unknown",
        observed_hash(raw.get("hash")),
        bounded_int(raw.get("width")),
        bounded_int(raw.get("height")),
        sum(measures.get(key, 0) for key in REACTION_KEYS),
        observed_model(raw.get("baseModel")),
        tuple(dict.fromkeys(v for value in versions[:32] if (v := bounded_int(value)) is not None)),
        tuple(measures.items()),
    )


class ListingGateway:
    """Read-only listing access. One collection and one interactive reservation at most."""

    def __init__(
        self,
        credential: Callable[[], tuple[int, str] | None],
        *,
        engine: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.credential = credential
        self.engine = engine
        self.clock = clock
        self.condition = threading.Condition()
        self.inflight: set[tuple[int, int, str | None]] = set()
        self.cache: OrderedDict[tuple[int, int, str | None], tuple[float, Page]] = OrderedDict()
        self.lanes = {"interactive": threading.Semaphore(1), "collection": threading.Semaphore(1)}
        self.interval = 0.15
        self.next_collection = 0.0
        self.blocked_until = 0.0
        self.poster_hints = ListingPosterHints()

    def fetch(
        self,
        rating: int,
        cursor: str | None,
        cancel: threading.Event,
        *,
        lane: Literal["interactive", "collection"] = "collection",
        expected_owner: int | None = None,
        allowed: Callable[[], bool] | None = None,
    ) -> Page:
        if type(rating) is not int or rating not in LEVELS.values():
            raise GatewayError("rating-parameter")
        if cursor is not None and (not cursor or len(cursor) > 1024 or not cursor.isprintable()):
            raise GatewayError("cursor-parameter")
        credentials = self.credential()
        if credentials is None or (expected_owner is not None and credentials[0] != expected_owner):
            raise GatewayError("civitai-sign-in-required", 60)
        if allowed is not None and not allowed():
            raise GatewayError("request-canceled")
        member, access = credentials
        key = (member, rating, cursor)
        deadline = time.monotonic() + 10
        with self.condition:
            while key in self.inflight:
                if cancel.is_set() or time.monotonic() >= deadline:
                    raise GatewayError("request-canceled")
                self.condition.wait(0.2)
            cached = self.cache.get(key)
            if cached and cached[0] > self.clock():
                self.cache.move_to_end(key)
                return cached[1]
            if self.blocked_until > self.clock():
                raise GatewayError("provider-backoff", self.blocked_until - self.clock())
            self.inflight.add(key)
        reservation = self.lanes[lane]
        acquired = False
        try:
            while not cancel.is_set() and time.monotonic() < deadline:
                if reservation.acquire(timeout=0.2):
                    acquired = True
                    break
            if not acquired:
                raise GatewayError("request-canceled")
            wait = 0.0
            with self.condition:
                if self.blocked_until > self.clock():
                    raise GatewayError("provider-backoff", self.blocked_until - self.clock())
                if lane == "collection":
                    wait = max(0.0, self.next_collection - self.clock())
                    self.next_collection = max(self.next_collection, self.clock()) + self.interval
            if cancel.wait(wait) or (allowed is not None and not allowed()):
                raise GatewayError("request-canceled")
            result = self._load(member, rating, cursor, access, cancel, allowed)
            if cancel.is_set() or (allowed is not None and not allowed()):
                raise GatewayError("request-canceled")
            with self.condition:
                self.interval = max(0.15, self.interval * 0.9)
                self.cache[key] = (self.clock() + 20, result)
                self.cache.move_to_end(key)
                while len(self.cache) > 16:
                    self.cache.popitem(last=False)
            return result
        finally:
            if acquired:
                reservation.release()
            with self.condition:
                self.inflight.remove(key)
                self.condition.notify_all()

    def fetch_period(
        self,
        feed: Feed,
        cancel: threading.Event,
        *,
        expected_owner: int | None = None,
        allowed: Callable[[], bool] | None = None,
    ) -> Page:
        """Open the exact half-day via the public, policy-enforcing listing route."""
        window = feed.window
        if not canonical_receipt(window.day, window.segment, window.start_ms, window.end_ms):
            raise CoverageError("invalid-feed-window")
        credential = self.credential()
        if not credential or (expected_owner is not None and credential[0] != expected_owner):
            raise GatewayError("civitai-sign-in-required", 60)
        owner = credential[0]

        def active() -> bool:
            current = self.credential()
            return (
                current is not None
                and current[0] == owner
                and not cancel.is_set()
                and (allowed is None or allowed())
            )

        if feed.cursor is not None:
            try:
                return self.fetch(
                    feed.rating, feed.cursor, cancel, expected_owner=owner, allowed=active
                )
            except GatewayError as error:
                if error.label != "listing-cursor-rejected":
                    raise
                raise GatewayError("retired-listing-cursor", terminal=True) from None

        def anchored(cursor: str) -> Page | None:
            try:
                page = self.fetch(feed.rating, cursor, cancel, expected_owner=owner, allowed=active)
            except GatewayError as error:
                if error.label != "listing-cursor-rejected":
                    raise
                return None
            if any(row.rating is not None and row.rating != feed.rating for row in page.rows):
                # The public endpoint may narrow rating scope. Do not try another
                # route to undo a provider restriction.
                raise GatewayError("listing-rating-unverified", 0, terminal=True)
            if not page.rows or any(row.created_ms > window.end_ms for row in page.rows):
                return None
            return page

        # A rest keyset anchor at (exclusive end, id zero) avoids offset seeks
        # through the current feed. Try the older public offset-at-time shape
        # only if the current shape does not prove its position.
        for cursor in (f"feed:{window.end_ms}:0", f"0|{window.end_ms}"):
            if page := anchored(cursor):
                return page
        raise GatewayError("history-window", 0, terminal=True)

    def fetch_creator(
        self,
        owner: int,
        creator: int,
        cursor: str | None,
        cancel: threading.Event,
        allowed: Callable[[], bool],
    ) -> Page:
        if (
            bounded_int(owner) is None
            or bounded_int(creator) is None
            or (cursor is not None and bounded_text(cursor, 1024) is None)
        ):
            raise GatewayError("creator-parameter")
        reservation = self.lanes["collection"]
        deadline = time.monotonic() + 10
        acquired = False
        try:
            while not cancel.is_set() and time.monotonic() < deadline:
                if reservation.acquire(timeout=0.2):
                    acquired = True
                    break
            if not acquired or not allowed():
                raise GatewayError("request-canceled")
            with self.condition:
                if self.blocked_until > self.clock():
                    raise GatewayError("provider-backoff", self.blocked_until - self.clock())
                wait = max(0.0, self.next_collection - self.clock())
                self.next_collection = max(self.next_collection, self.clock()) + self.interval
            if cancel.wait(wait) or not allowed():
                raise GatewayError("request-canceled")
            grant = self.credential()
            if grant is None or grant[0] != owner:
                raise GatewayError("civitai-sign-in-required")
            params = {
                "userId": str(creator),
                "sort": "Oldest",
                "period": "AllTime",
                "browsingLevel": str(RATING_MASK),
                "limit": str(MAX_PAGE),
                "withMeta": "false",
            }
            if cursor is not None:
                params["cursor"] = cursor
            result = self._request_page(params, grant[1], cancel, owner, RATING_MASK, allowed)
            if not allowed() or cancel.is_set():
                raise GatewayError("request-canceled")
            return result
        finally:
            if acquired:
                reservation.release()

    def _load(
        self,
        owner: int,
        rating: int,
        cursor: str | None,
        access: str,
        cancel: threading.Event,
        allowed: Callable[[], bool] | None = None,
    ) -> Page:
        params = {
            "browsingLevel": str(rating),
            "limit": str(MAX_PAGE),
            "sort": "Newest",
            "period": "AllTime",
            "withMeta": "false",
        }
        if cursor is not None:
            params["cursor"] = cursor
        return self._request_page(params, access, cancel, owner, rating, allowed)

    def _request_page(
        self,
        params: dict[str, str],
        access: str,
        cancel: threading.Event,
        owner: int,
        scope: int,
        allowed: Callable[[], bool] | None = None,
    ) -> Page:
        headers = {
            "Authorization": "Bearer " + access,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        end = time.monotonic() + 18
        try:
            with (
                httpx.Client(
                    timeout=8, follow_redirects=False, trust_env=False, transport=self.engine
                ) as client,
                client.stream("GET", ENDPOINT, params=params, headers=headers) as response,
            ):
                status = response.status_code
                if status == 429 or status >= 500:
                    delay = max(5.0, retry_after(response.headers.get("Retry-After"), self.clock()))
                    with self.condition:
                        self.interval = min(5.0, self.interval * 2)
                        self.blocked_until = self.clock() + delay
                    raise GatewayError("provider-backoff", delay)
                if status == 400 and "cursor" in params:
                    raise GatewayError("listing-cursor-rejected")
                if status in (401, 403):
                    raise GatewayError("civitai-access-denied", 60)
                if (
                    status != 200
                    or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise GatewayError("listing-response")
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if cancel.is_set():
                        raise GatewayError("request-canceled")
                    if time.monotonic() >= end or len(data) + len(chunk) > MAX_BYTES:
                        raise GatewayError("listing-budget")
                    data.extend(chunk)
            payload = json.loads(data)
        except httpx.HTTPError, ValueError, RecursionError:
            raise GatewayError("civitai-unavailable", 30) from None
        if not isinstance(payload, dict):
            raise CoverageError("listing-invalid")
        entries, metadata = payload.get("items"), payload.get("metadata")
        if (
            not isinstance(entries, list)
            or len(entries) > MAX_PAGE
            or not isinstance(metadata, dict)
        ):
            raise CoverageError("listing-invalid")
        next_cursor = metadata.get("nextCursor")
        if type(next_cursor) is int:
            next_cursor = str(next_cursor)
        if next_cursor is not None and not isinstance(next_cursor, str):
            raise CoverageError("invalid-cursor")
        rows = tuple(normalize(item) for item in entries)
        if cancel.is_set() or (allowed is not None and not allowed()):
            raise GatewayError("request-canceled")
        self.poster_hints.capture(owner, scope, entries, rows)
        return Page(rows, next_cursor)
