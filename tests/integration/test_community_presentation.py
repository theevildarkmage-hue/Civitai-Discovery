from collections.abc import Callable
from dataclasses import replace
from typing import Literal

import pytest
from discovery_core.community import PRESENTATION_PAGES, Community, CommunityScope
from discovery_core.community_wire import CommunityArt, CommunityError, EdgeOperation

OWNER = 17


class Feed:
    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        if operation == "status":
            return {
                "member": {"id": owner},
                "development": False,
                "beta": {"available": True, "accessMode": "public"},
                "quota": {"used": 0, "limit": 3, "resetsAt": "2026-11-30T00:00:00Z"},
            }
        assert operation == "gallery" and fields["limit"] == 8
        cursor = fields["cursor"]
        assert cursor is None or isinstance(cursor, str)
        items = (
            [100, 110]
            if cursor is None
            else [100, 120]
            if cursor == "90"
            else [100, 200 - int(cursor)]
        )
        next_cursor = "90" if cursor is None else str(int(cursor) - 1)
        return {
            "feedVersion": 3,
            "nextCursor": next_cursor,
            "items": [
                {
                    "imageId": item,
                    "creatorId": 31 if item == 100 or item > 110 else 32,
                    "recommender": "Synthetic member",
                    "submittedAt": "2026-11-25T12:00:00Z",
                }
                for item in items
            ],
        }


class Provider:
    def __init__(self) -> None:
        self.calls: list[int] = []

    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        assert owner == OWNER and allowed() and deadline > 0 and not tags
        self.calls.append(artwork)
        maker = 31 if artwork == 100 or artwork > 110 else 32
        kind: Literal["image", "video"] = "video" if artwork == 120 else "image"
        return CommunityArt(
            artwork, maker, f"Creator {maker}", kind, 1, "https://image.civitai.com/sample", None
        )


def test_appended_presentation_deduplicates_and_selects_only_eligible_creator() -> None:
    provider = Provider()
    community = Community(Feed(), provider)
    scope = CommunityScope(
        "community", OWNER, "approval", "policy", frozenset({1}), True, True, None
    )
    first = community.page(scope, None, lambda: True)
    assert first["more"] == "90" and first["canAppend"] is True
    with pytest.raises(CommunityError, match="expired"):
        community.page(scope, "87", lambda: True, append=True)
    merged = community.page(scope, "90", lambda: True, append=True)
    assert merged["more"] == "89" and provider.calls == [100, 110, 120]
    exact = community.select_artwork(scope, 100, None, "older", "all")
    assert (exact["id"], exact["position"], exact["works"]) == (120, 2, 2)
    assert community.select_artwork(scope, 120, None, "older", "all")["id"] == 100
    unavailable = frozenset({(100, "https://image.civitai.com/sample", "image")})
    assert community.select_artwork(scope, 100, None, "older", "all", unavailable)["id"] == 120
    assert community.select_artwork(scope, None, 31, 2, "image", unavailable) == {"exhausted": True}
    assert community.select_artwork(scope, None, 31, 1, "video")["id"] == 120
    assert community.select_artwork(scope, 110, None, "older", "all")["id"] == 110
    for denied in (replace(scope, owner=OWNER + 1), replace(scope, policy="old")):
        with pytest.raises(CommunityError, match="expired"):
            community.select_artwork(denied, 100, None, "older", "all")
    with pytest.raises(CommunityError, match="expired"):
        community.select_artwork(scope, 100, None, "older", "video")

    cursor: object = merged["more"]
    final = merged
    for _ in range(PRESENTATION_PAGES - 2):
        assert isinstance(cursor, str)
        final = community.page(scope, cursor, lambda: True, append=True)
        cursor = final["more"]
    assert final["canAppend"] is False and isinstance(cursor, str)
    with pytest.raises(CommunityError, match="expired"):
        community.page(scope, cursor, lambda: True, append=True)
    community.page(scope, cursor, lambda: True)
    with pytest.raises(CommunityError, match="expired"):
        community.select_artwork(scope, 120, None, "older", "all")
