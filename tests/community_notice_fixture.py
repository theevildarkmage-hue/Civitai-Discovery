from collections.abc import Callable
from typing import Literal

from discovery_core.community import PAGE, CommunityScope
from discovery_core.community_wire import CommunityArt, EdgeOperation


def row(artwork: int, day: int = 25) -> dict[str, object]:
    return {
        "imageId": artwork,
        "creatorId": 100 + artwork,
        "recommender": "Fixture member",
        "submittedAt": f"2024-11-{day}T12:00:00Z",
    }


class Feed:
    def __init__(self) -> None:
        self.rows: dict[str | None, tuple[list[dict[str, object]], str | None]] = {
            None: ([row(1)], "100"),
            "100": ([row(2, 22)], None),
        }
        self.calls: list[str | None] = []
        self.stale = False
        self.on_feed: Callable[[], None] | None = None

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        assert owner == 7
        if operation == "status":
            return {
                "member": {"id": 7},
                "development": False,
                "beta": {"available": True, "accessMode": "public", "submissions": True},
                "quota": {"used": 0, "limit": 3, "resetsAt": "2024-11-26T12:00:00Z"},
            }
        assert operation == "gallery" and fields["limit"] == PAGE
        cursor = fields["cursor"]
        assert cursor is None or isinstance(cursor, str)
        self.calls.append(cursor)
        if self.on_feed:
            callback, self.on_feed = self.on_feed, None
            callback()
        items, next_cursor = self.rows[cursor]
        return {
            "feedVersion": 3,
            "items": items,
            "nextCursor": next_cursor,
            "cache": {"state": "stale" if self.stale else "ready"},
        }


class Metadata:
    def lookup(
        self, artwork: int, owner: int, allowed: Callable[[], bool], deadline: float, *, tags: bool
    ) -> CommunityArt | None:
        assert owner == 7 and allowed() and not tags
        kind: Literal["image", "video"] = "video" if artwork == 11 else "image"
        return CommunityArt(
            artwork,
            100 + artwork,
            f"Creator {artwork}",
            kind,
            16 if artwork == 10 else 1,
            "https://image.civitai.com/fixture/a",
            None,
        )


SCOPE = CommunityScope(
    "community", 7, "current approval", "read policy", frozenset({1}), True, True, None
)
