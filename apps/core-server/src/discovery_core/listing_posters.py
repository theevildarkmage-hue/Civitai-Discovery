"""Short-lived first-party still hints carried by already authorized listing responses."""

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from .archive import ALL_RATINGS, Artwork, approved_preview

RATING_MASK = sum(ALL_RATINGS)
TRANSFORM = re.compile(
    r"(?:anim|optimized|transcode)=(?:true|false)|(?:width|height|quality|skip)=[0-9]{1,6}",
    re.ASCII,
)


def bounded_poster(source: str) -> str | None:
    """Resize recognized unsigned transforms. Never accept or forward a signed URL."""
    if not source.isprintable() or approved_preview(source) != source:
        return None
    parts = urlsplit(source)
    pieces = parts.path.rsplit("/", 2)
    if len(pieces) != 3 or not pieces[-1]:
        return source
    options = pieces[-2].split(",")
    if len(options) > 12 or not all(TRANSFORM.fullmatch(part) for part in options):
        return source
    pieces[-2] = ",".join(
        [*(part for part in options if not part.startswith("width=")), "width=768"]
    )
    result = urlunsplit(parts._replace(path="/".join(pieces)))
    return approved_preview(result)


@dataclass(frozen=True)
class Hint:
    stamp: float
    poster: str
    size: int


class ListingPosterHints:
    def __init__(
        self,
        *,
        max_entries: int = 2048,
        max_bytes: int = 2 * 1024 * 1024,
        ttl: float = 24 * 60 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1 or max_bytes < 1 or ttl <= 0:
            raise ValueError("Poster hint budgets must be positive.")
        self.entries: OrderedDict[tuple[int, int, str, int], Hint] = OrderedDict()
        self.max_entries, self.max_bytes, self.ttl, self.clock = max_entries, max_bytes, ttl, clock
        self.bytes = 0
        self.lock = threading.Lock()

    def _drop(self, key: tuple[int, int, str, int]) -> None:
        self.bytes -= self.entries.pop(key).size

    def capture(
        self, owner: int, mask: int, raw: Sequence[object], artwork: tuple[Artwork, ...]
    ) -> None:
        if not 1 <= owner <= 2**53 - 1 or not 0 < mask <= RATING_MASK or len(raw) != len(artwork):
            return
        with self.lock:
            now = self.clock()
            for value, row in zip(raw, artwork, strict=True):
                if (
                    row.media_type != "video"
                    or row.availability != "available"
                    or row.rating is None
                    or row.rating not in ALL_RATINGS
                    or not mask & row.rating
                    or not isinstance(row.thumbnail, str)
                    or not row.thumbnail.isprintable()
                    or approved_preview(row.thumbnail) != row.thumbnail
                    or not isinstance(value, dict)
                    or value.get("id") != row.id
                ):
                    continue
                thumbnail = value.get("thumbnail")
                candidate = thumbnail.get("url") if isinstance(thumbnail, dict) else None
                if not isinstance(candidate, str) or approved_preview(candidate) != candidate:
                    continue
                poster = bounded_poster(candidate)
                if poster is None or poster == row.thumbnail:
                    continue
                key = (owner, row.id, row.thumbnail, mask)
                size = len(row.thumbnail.encode()) + len(poster.encode())
                if size > self.max_bytes:
                    continue
                if key in self.entries:
                    self._drop(key)
                self.entries[key] = Hint(now, poster, size)
                self.bytes += size
                while len(self.entries) > self.max_entries or self.bytes > self.max_bytes:
                    self._drop(next(iter(self.entries)))

    def lookup(self, owner: int, artwork: int, source: str, ratings: frozenset[int]) -> str | None:
        allowed = sum(ratings.intersection(ALL_RATINGS))
        if not allowed:
            return None
        with self.lock:
            now = self.clock()
            subset, best = allowed, None
            while subset:
                key = (owner, artwork, source, subset)
                if (hint := self.entries.get(key)) is not None:
                    if not 0 <= now - hint.stamp < self.ttl:
                        self._drop(key)
                    elif best is None or hint.stamp > best[1].stamp:
                        best = key, hint
                subset = (subset - 1) & allowed
            if best is None:
                return None
            self.entries.move_to_end(best[0])
            return best[1].poster
