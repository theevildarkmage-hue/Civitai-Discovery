"""Persistent local capture schedule and single-flight collector."""

import math
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime

from .archive import (
    ALL_RATINGS,
    Archive,
    CollectionRetired,
    CoverageError,
    Feed,
    Window,
    finished_windows,
)
from .civitai_gateway import GatewayError, Page

PeriodFetch = Callable[[Feed, threading.Event], Page]


class Collection:
    def __init__(
        self,
        archive: Archive,
        fetch: Callable[[int, str | None, threading.Event], Page],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        ratings: Callable[[], tuple[int, ...]] = lambda: ALL_RATINGS,
        on_retry: Callable[[], None] = lambda: None,
        period_fetch: PeriodFetch | None = None,
        peer_archive: Archive | None = None,
    ) -> None:
        self.archive = archive
        self.fetch = fetch
        self.period_fetch = period_fetch
        self.peer_archive = peer_archive
        self.clock = clock
        self.ratings = ratings
        self.on_retry = on_retry
        self.active = threading.Lock()
        self.cancel = threading.Event()

    def windows(self, day: date | None = None) -> tuple[Window, ...]:
        now = self.clock()
        if day is None:
            return tuple(finished_windows(now))
        windows = Window.on(day, "morning"), Window.on(day, "evening")
        if windows[-1].end_ms > int(now.timestamp() * 1000):
            raise ValueError("Choose a finished calendar day.")
        return windows

    def trigger(
        self,
        *,
        day: date | None = None,
        interval: int = 24,
        manual: bool = False,
        slot: int | None = None,
        targets: tuple[Window, ...] | None = None,
    ) -> int:
        if interval not in (12, 24):
            raise ValueError("Choose 12 or 24 hours.")
        now = self.clock()
        stamp = int(now.timestamp())
        if (
            day is None
            and slot is None
            and not manual
            and not self.archive.scheduled(stamp, interval)
        ):
            return 0
        windows = self.windows(day) if targets is None else targets
        receipt = (stamp if slot is None else slot) if day is None and not manual else None
        count = self.archive.queue(
            windows, explicit=manual, ratings=self.ratings(), receipt=receipt
        )
        if manual and self.cancel.is_set():
            self.cancel = threading.Event()
        return count

    def pause(self) -> int:
        self.cancel.set()
        return self.archive.pause()

    def tick(
        self,
        pages: int = 3,
        *,
        windows: tuple[Window, ...] | None = None,
        allowed: Callable[[], bool] = lambda: True,
        review_commit: bool = False,
        stop_on_terminal: bool = False,
        scoped_period: PeriodFetch | None = None,
    ) -> int:
        if not 1 <= pages <= 20 or not self.active.acquire(blocking=False):
            return 0
        performed = 0
        cancel = self.cancel
        period_fetch = scoped_period or self.period_fetch
        try:
            for _ in range(pages):
                if cancel.is_set() or not allowed():
                    break
                now = int(self.clock().timestamp())
                feed = self.archive.due(now, ratings=self.ratings(), windows=windows)
                if feed is None:
                    break
                if feed.pages >= 1000:
                    self.archive.retry(feed, now, "page-limit", paused=True)
                    continue
                try:
                    page = (
                        period_fetch(feed, cancel)
                        if period_fetch is not None
                        else self.fetch(feed.rating, feed.cursor, cancel)
                    )
                    if cancel.is_set() or not allowed() or feed.rating not in self.ratings():
                        break
                    self.archive.commit_page(
                        feed,
                        page.rows,
                        page.cursor,
                        observed_at=now,
                        ordered=True,
                        covered=page.covered,
                        still_authorized=allowed if review_commit else None,
                        verify_volume=self.period_fetch is not None,
                        peer_archive=self.peer_archive,
                    )
                except CollectionRetired:
                    break
                except CoverageError as error:
                    if cancel.is_set() or not allowed():
                        break
                    self.archive.retry(feed, now + 60, str(error), paused=feed.attempts >= 2)
                except GatewayError as error:
                    if cancel.is_set() or not allowed():
                        break
                    if error.terminal:
                        retired = error.label == "retired-listing-cursor"
                        delay = 30 * 60 if retired else 6 * 3600
                        self.archive.retry(
                            feed,
                            now if stop_on_terminal else now + delay,
                            error.label,
                            paused=stop_on_terminal,
                            restart=retired and not stop_on_terminal,
                        )
                        if not stop_on_terminal:
                            self.on_retry()
                        performed += 1
                        break
                    floor = min(900, 30 * (2 ** min(5, feed.attempts)))
                    self.archive.retry(
                        feed, now + math.ceil(max(floor, error.retry_in)), error.label
                    )
                    self.on_retry()
                    break
                performed += 1
        finally:
            self.active.release()
        return performed
