"""Persistent local capture schedule and single-flight collector."""

import math
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime

from .archive import ALL_RATINGS, Archive, CoverageError, Window, finished_windows
from .civitai_gateway import GatewayError, Page


class Collection:
    def __init__(
        self,
        archive: Archive,
        fetch: Callable[[int, str | None, threading.Event], Page],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        ratings: Callable[[], tuple[int, ...]] = lambda: ALL_RATINGS,
    ) -> None:
        self.archive = archive
        self.fetch = fetch
        self.clock = clock
        self.ratings = ratings
        self.active = threading.Lock()
        self.cancel = threading.Event()

    def trigger(self, *, day: date | None = None, interval: int = 24, manual: bool = False) -> int:
        if interval not in (12, 24):
            raise ValueError("Choose 12 or 24 hours.")
        now = self.clock()
        stamp = int(now.timestamp())
        if day is None:
            if not manual and not self.archive.scheduled(stamp, interval):
                return 0
            windows = finished_windows(now)
        else:
            windows = [Window.on(day, "morning"), Window.on(day, "evening")]
            if windows[-1].end_ms > stamp * 1000:
                raise ValueError("Choose a finished calendar day.")
        count = self.archive.queue(windows, explicit=manual, ratings=self.ratings())
        if manual:
            self.cancel = threading.Event()
        if day is None:
            self.archive.mark_trigger(stamp)
        return count

    def pause(self) -> int:
        self.cancel.set()
        return self.archive.pause()

    def tick(self, pages: int = 3) -> int:
        if not 1 <= pages <= 20 or not self.active.acquire(blocking=False):
            return 0
        performed = 0
        cancel = self.cancel
        try:
            for _ in range(pages):
                if cancel.is_set():
                    break
                now = int(self.clock().timestamp())
                feed = self.archive.due(now, ratings=self.ratings())
                if feed is None:
                    break
                if feed.pages >= 1000:
                    self.archive.retry(feed, now, "page-limit", paused=True)
                    continue
                try:
                    page = self.fetch(feed.rating, feed.cursor, cancel)
                    if cancel.is_set():
                        break
                    self.archive.commit_page(
                        feed,
                        page.rows,
                        page.cursor,
                        observed_at=now,
                        ordered=True,
                        covered=page.covered,
                    )
                except CoverageError as error:
                    self.archive.retry(feed, now + 60, str(error), paused=feed.attempts >= 2)
                except GatewayError as error:
                    if cancel.is_set():
                        break
                    floor = min(900, 30 * (2 ** min(5, feed.attempts)))
                    self.archive.retry(
                        feed, now + math.ceil(max(floor, error.retry_in)), error.label
                    )
                    break
                performed += 1
        finally:
            self.active.release()
        return performed
