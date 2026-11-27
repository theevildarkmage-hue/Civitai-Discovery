"""Short-lived presentation evidence for media confirmed missing upstream."""

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass

MISSING_TTL = 60
MAX_EVIDENCE = 512
MissingArtwork = tuple[int, str, str]


@dataclass(frozen=True)
class MediaScope:
    owner: int | None
    app: str
    view: Hashable


class MediaAvailability:
    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.lock = threading.Lock()
        self.entries: OrderedDict[tuple[MediaScope, MissingArtwork], float] = OrderedDict()

    def remember(self, scope: MediaScope, artwork: MissingArtwork) -> None:
        with self.lock:
            key = (scope, artwork)
            self.entries[key] = self.clock() + MISSING_TTL
            self.entries.move_to_end(key)
            while len(self.entries) > MAX_EVIDENCE:
                self.entries.popitem(last=False)

    def known(self, scope: MediaScope) -> frozenset[MissingArtwork]:
        with self.lock:
            now = self.clock()
            while self.entries and next(iter(self.entries.values())) <= now:
                self.entries.popitem(last=False)
            return frozenset(artwork for key, artwork in self.entries if key == scope)
