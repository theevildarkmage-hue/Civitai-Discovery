"""Explicit Civitai artist hiding with authoritative mirror confirmation."""

import time
from collections import deque
from collections.abc import Callable
from threading import Lock

import httpx

from .civitai_gateway import bounded_int, bounded_text
from .content_mirror import ContentMirror
from .content_policy import ContentShape, normalize_controls
from .gallery_actions import ActionRejected, ActionUncertain
from .social_gateway import SocialError, SocialGateway


class ArtistGrantRequired(ValueError):
    pass


class HideWire(SocialGateway):
    def hide(
        self,
        owner: int,
        artist: int,
        username: str,
        mirror: ContentMirror,
        deadline: float,
        allowed: Callable[[], bool],
    ) -> None:
        result = self._extract(
            self._wire(
                "hiddenPreferences.toggleHidden",
                {},
                owner,
                mirror.stop,
                deadline,
                allowed,
                body_limit=65_536,
                post_data={
                    "json": {
                        "kind": "user",
                        "data": [{"id": artist, "username": username}],
                        "hidden": True,
                    }
                },
            )
        )
        if result is False or isinstance(result, dict) and result.get("success") is False:
            raise SocialError("hide-not-confirmed")


def provider_confirms_hidden(raw: object, owner: int, creator: int) -> bool:
    # Validate the entire snapshot before trusting any one row. A block is not a hide.
    normalize_controls(raw, owner, "0" * 32, 0)
    assert isinstance(raw, dict)
    return any(
        row["id"] == creator and row.get("hidden", True) is True for row in raw["hiddenUsers"]
    )


class ArtistHiding:
    def __init__(
        self,
        content: ContentMirror,
        credential: Callable[[int], tuple[int, str] | None],
        engine: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.content = content
        self.credential = credential
        self.engine = engine
        self.clock = clock
        self.lock = Lock()
        self.events: deque[float] = deque()

    def hide(
        self, owner: int, expected: int | None, name: str, allowed: Callable[[], bool]
    ) -> dict[str, object]:
        with self.lock:
            now = self.clock()
            while self.events and self.events[0] <= now - 10:
                self.events.popleft()
            if len(self.events) >= 4:
                raise ActionRejected("Artist actions are temporarily busy.")
            self.events.append(now)
        changed = False
        started = False
        deadline = time.monotonic() + 12
        gateway, stop = self.content.gateway, self.content.stop

        def scoped_credential() -> tuple[int, str] | None:
            current = self.credential(owner)
            return current if current is not None and allowed() else None

        def fetch() -> object:
            nonlocal started, changed
            profiles = gateway.creator_profiles((name,), owner, stop, deadline, allowed)
            row = profiles[0] if len(profiles) == 1 else None
            if (
                not isinstance(row, dict)
                or (artist := bounded_int(row.get("id"))) is None
                or artist == owner
                or expected is not None
                and artist != expected
                or (username := bounded_text(row.get("username"), 200)) is None
                or username.casefold() != name.casefold()
            ):
                raise ActionRejected("The artist identity could not be verified.")
            raw = gateway.content_controls(owner, stop, deadline, allowed)
            if provider_confirms_hidden(raw, owner, artist):
                return raw
            if scoped_credential() is None:
                raise ActionRejected("Civitai Content Control changes are no longer allowed.")
            started = True
            HideWire(scoped_credential, self.engine).hide(
                owner, artist, username, self.content, deadline, allowed
            )
            raw = gateway.content_controls(owner, stop, deadline, allowed)
            if not provider_confirms_hidden(raw, owner, artist):
                raise ContentShape("hide-not-confirmed")
            changed = True
            return raw

        try:
            self.content.import_snapshot(owner, allowed, fetch)
        except (ContentShape, OSError, SocialError) as error:
            if started:
                raise ActionUncertain(
                    "Could not confirm the hide. Check your Civitai Content Controls."
                ) from error
            raise ActionRejected(
                "Civitai Content Controls could not be read. Try again."
            ) from error
        return {"hidden": True, "changed": changed}
