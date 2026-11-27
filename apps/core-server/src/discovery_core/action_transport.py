"""Narrow Civitai transport for account actions, separate from presentation and reads."""

import json
import time
from collections.abc import Callable
from threading import Event

from .card_metadata import artwork_totals
from .civitai_gateway import bounded_int
from .gallery_actions import ActionCommand
from .social_gateway import REACTIONS, SocialError, SocialGateway, following


class ActionWire(SocialGateway):
    def followed_creators(
        self,
        owner: int,
        allowed: Callable[[], bool],
    ) -> frozenset[int]:
        return following(
            self._read(
                "user.getFollowingUsers", None, owner, Event(), time.monotonic() + 4, allowed
            )
        )

    def action_totals(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        allowed: Callable[[], bool],
    ) -> dict[str, int]:
        raw = self.trait_batch(
            "image.get", (artwork,), owner, Event(), time.monotonic() + 3, allowed
        )[0]
        if (
            not isinstance(raw, dict)
            or bounded_int(raw.get("id")) != artwork
            or not isinstance(stats := raw.get("stats"), dict)
        ):
            return {}
        if creator is not None:
            user = raw.get("user")
            if not isinstance(user, dict) or bounded_int(user.get("id")) != creator:
                return {}
        return artwork_totals(stats)

    def action_read(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        allowed: Callable[[], bool],
    ) -> tuple[bool | None, frozenset[str]]:
        stop, deadline = Event(), time.monotonic() + 10
        if artwork == 0 and creator is not None and creator != owner:
            listed = self._read("user.getFollowingUsers", None, owner, stop, deadline, allowed)
            return creator in following(listed), frozenset()
        response = self._extract(
            self._wire(
                "reaction.getMyImageReactions",
                {"input": json.dumps({"json": {"imageIds": [artwork]}})},
                owner,
                stop,
                deadline,
                allowed,
            )
        )
        if not isinstance(response, dict):
            raise SocialError("reaction-shape")
        reactions = response.get(str(artwork), [])
        if (
            len(response) > 1
            or any(key != str(artwork) for key in response)
            or not isinstance(reactions, list)
            or len(reactions) > len(REACTIONS)
            or any(not isinstance(item, str) or item not in REACTIONS for item in reactions)
        ):
            raise SocialError("reaction-shape")
        if creator is None or creator == owner:
            return None, frozenset(reactions)
        listed = self._read("user.getFollowingUsers", None, owner, stop, deadline, allowed)
        return creator in following(listed), frozenset(reactions)

    def action_toggle(
        self,
        owner: int,
        artwork: int,
        creator: int | None,
        command: ActionCommand,
        allowed: Callable[[], bool],
    ) -> None:
        payload: dict[str, object]
        if command.kind == "follow" and creator is not None and creator != owner:
            method = "user.toggleFollow"
            payload = {"targetUserId": creator}
        elif command.kind == "reaction" and command.reaction is not None:
            method = "reaction.toggle"
            payload = {"entityId": artwork, "entityType": "image", "reaction": command.reaction}
        else:
            raise SocialError("invalid-action")
        self._extract(
            self._wire(
                method,
                {},
                owner,
                Event(),
                time.monotonic() + 6,
                allowed,
                body_limit=65_536,
                post_data={"json": payload},
            )
        )
