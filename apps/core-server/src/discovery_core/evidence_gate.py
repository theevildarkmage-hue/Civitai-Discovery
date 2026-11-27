"""An evidence store has only one concurrent provider collector."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from .social_gateway import SocialError


class EvidenceGate:
    def __init__(self) -> None:
        self.lock = threading.Lock()

    @contextmanager
    def collecting(self) -> Iterator[None]:
        if not self.lock.acquire(blocking=False):
            raise SocialError("provider-busy")
        try:
            yield
        finally:
            self.lock.release()
