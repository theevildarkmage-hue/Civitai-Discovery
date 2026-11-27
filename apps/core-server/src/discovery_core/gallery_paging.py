"""Pinned, owner-bound order for continuous gallery reading."""

import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from .archive_gallery import MAX_OFFSET, PAGE_SIZE

ORDER_LIMIT = MAX_OFFSET + PAGE_SIZE
MAX_ACTIVE = 8
SESSION_TTL = 20 * 60


class GalleryPageExpired(ValueError):
    pass


@dataclass(frozen=True)
class PagingScope:
    app: str
    approval: str
    owner: int | None
    day: str
    segment: Literal["all", "morning", "evening"]
    media: str
    models: tuple[str, ...]
    ratings: tuple[str, ...]
    content_key: str
    mode: str
    personal_generation: str | None = None
    volume_limit: int | None = None


@dataclass(frozen=True)
class PinnedOrder:
    scope: PagingScope
    by_order: tuple[dict[str, object], ...]
    metadata: dict[str, object]
    expires: float


class GalleryPaging:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.lock = threading.Lock()
        self.sessions: OrderedDict[str, PinnedOrder] = OrderedDict()

    def begin(
        self,
        scope: PagingScope,
        cards: Sequence[dict[str, object]],
        metadata: Mapping[str, object],
    ) -> str:
        order: dict[int, dict[str, object]] = {}
        for card in cards[:ORDER_LIMIT]:
            ident = card.get("id")
            if type(ident) is int and ident > 0 and ident not in order:
                order[ident] = card
        token = secrets.token_hex(16)
        now = self.clock()
        with self.lock:
            expired = [key for key, receipt in self.sessions.items() if receipt.expires <= now]
            for key in expired:
                self.sessions.pop(key)
            self.sessions[token] = PinnedOrder(
                scope, tuple(order.values()), dict(metadata), now + SESSION_TTL
            )
            while len(self.sessions) > MAX_ACTIVE:
                self.sessions.popitem(last=False)
        return token

    def page(
        self,
        token: str,
        scope: PagingScope,
        offset: int,
    ) -> tuple[tuple[dict[str, object], ...], dict[str, object], bool]:
        if not 0 <= offset < ORDER_LIMIT:
            raise ValueError("That gallery page is out of range.")
        now = self.clock()
        with self.lock:
            receipt = self.sessions.get(token)
            if receipt is None or receipt.scope != scope or receipt.expires <= now:
                raise GalleryPageExpired(
                    "Refresh the gallery before continuing with its new scope."
                )
            self.sessions.move_to_end(token)
            self.sessions[token] = replace(receipt, expires=now + SESSION_TTL)
            return (
                receipt.by_order[offset : offset + PAGE_SIZE],
                dict(receipt.metadata),
                offset + PAGE_SIZE < len(receipt.by_order),
            )
