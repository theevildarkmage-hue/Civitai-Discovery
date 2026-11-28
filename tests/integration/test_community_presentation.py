from collections.abc import Callable
from dataclasses import replace
from typing import Literal

import pytest
from discovery_core.community import PRESENTATION_PAGES, Community, CommunityCommand, CommunityScope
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


class AdmissionFeed(Feed):
    def __init__(self) -> None:
        self.calls: list[tuple[EdgeOperation, dict[str, object]]] = []
        self.member = OWNER
        self.mode = "public"
        self.development = False

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        self.calls.append((operation, fields))
        if operation == "status":
            return {
                **super().request(owner, operation, fields),
                "member": {"id": self.member},
                "development": self.development,
                "beta": {"available": True, "accessMode": self.mode, "reporting": True},
            }
        if operation == "gallery":
            result = super().request(owner, operation, fields)
            original = result["items"]
            assert isinstance(original, list)
            first = original[0]
            return {
                **result,
                "items": [
                    *original,
                    *[{**first, "imageId": item} for item in (120, 130, 140)],
                ],
            }
        assert operation == "report"
        return {"reported": True}


def admission_scope() -> CommunityScope:
    return CommunityScope(
        "community", OWNER, "approval", "policy", frozenset({1}), True, True, None
    )


@pytest.mark.parametrize(
    ("member", "mode", "development", "expected"),
    [
        (OWNER + 1, "public", False, "reconnect"),
        (OWNER, "invite", False, "denied"),
        (OWNER, "public", True, "denied"),
    ],
)
def test_feed_denies_wrong_member_or_non_public_installation_before_content(
    member: int, mode: str, development: bool, expected: str
) -> None:
    feed = AdmissionFeed()
    feed.member, feed.mode, feed.development = member, mode, development
    artwork = Provider()
    service = Community(feed, artwork)
    with pytest.raises(CommunityError, match=f"^{expected}$"):
        service.page(admission_scope(), None, lambda: True)
    assert feed.calls == [("status", {})]
    assert artwork.calls == [] and service.pages == {}


def test_prepare_and_notice_recheck_authority_before_any_new_feed_or_media() -> None:
    feed, artwork = AdmissionFeed(), Provider()
    service = Community(feed, artwork)
    scope = admission_scope()
    ready = service.page(scope, None, lambda: True, progressive=True)
    key = ready["resumeKey"]
    assert ready["canPrepare"] is True and isinstance(key, str)
    before = service.pages[scope.app]
    observed = list(artwork.calls)
    feed.member = OWNER + 1
    feed.calls.clear()
    with pytest.raises(CommunityError, match="^reconnect$"):
        service.prepare(scope, key, lambda: True)
    with pytest.raises(CommunityError, match="^reconnect$"):
        service.notice(scope, "all", lambda: True)
    assert feed.calls == [("status", {}), ("status", {})]
    assert service.pages[scope.app] is before
    assert artwork.calls == observed


def test_expired_presentation_is_not_revalidated_or_used_for_reports() -> None:
    feed = AdmissionFeed()
    service = Community(feed, Provider())
    scope = admission_scope()
    first = service.page(scope, None, lambda: True)
    key = first["resumeKey"]
    assert isinstance(key, str)
    visible = CommunityCommand(action="report", artwork=100, reason="unavailable")
    not_presented = CommunityCommand(action="report", artwork=987, reason="unavailable")
    feed.calls.clear()
    with pytest.raises(CommunityError, match="^expired$"):
        service.command(scope, not_presented, lambda: True)
    assert feed.calls == [("status", {})]
    assert service.command(scope, visible, lambda: True) == {"state": "reported"}
    assert feed.calls[-1] == ("report", {"artwork": 100, "reason": "unavailable"})
    service.pages[scope.app] = replace(service.pages[scope.app], expires=0)
    feed.calls.clear()
    with pytest.raises(CommunityError, match="^expired$"):
        service.resume(scope, key, lambda: True)
    assert feed.calls == []
    with pytest.raises(CommunityError, match="^expired$"):
        service.command(scope, visible, lambda: True)
    assert feed.calls == [("status", {})]


def test_explicit_recommendation_retry_reuses_the_confirmed_intent_key() -> None:
    class BusyOnce(AdmissionFeed):
        def __init__(self) -> None:
            super().__init__()
            self.keys: list[object] = []

        def request(
            self, owner: int, operation: EdgeOperation, fields: dict[str, object]
        ) -> dict[str, object]:
            if operation == "status":
                value = super().request(owner, operation, fields)
                value["beta"] = {"available": True, "accessMode": "public", "submissions": True}
                return value
            if operation == "verify":
                return {"imageId": fields["artwork"]}
            assert operation == "recommend"
            self.keys.append(fields["idempotencyKey"])
            if len(self.keys) == 1:
                raise CommunityError("busy")
            return {
                "imageId": fields["artwork"],
                "quota": {"used": 1, "limit": 3, "resetsAt": "2026-11-30T00:00:00Z"},
            }

    feed = BusyOnce()
    service = Community(feed, Provider())
    scope = admission_scope()
    review = service.command(scope, CommunityCommand(action="verify", artwork=100), lambda: True)
    ticket = review["intent"]
    assert isinstance(ticket, str)
    command = CommunityCommand(action="recommend", intent=ticket)
    with pytest.raises(CommunityError, match="^recommendation-unconfirmed$"):
        service.command(scope, command, lambda: True)
    assert len(feed.keys) == 1
    assert service.command(scope, command, lambda: True)["state"] == "submitted"
    assert len(feed.keys) == 2 and feed.keys[0] == feed.keys[1]
    with pytest.raises(CommunityError, match="^expired$"):
        service.command(scope, command, lambda: True)
    assert len(feed.keys) == 2


def test_feed_never_displays_artwork_when_provider_creator_conflicts() -> None:
    class ConflictingCreator(Provider):
        def lookup(
            self,
            artwork: int,
            owner: int,
            allowed: Callable[[], bool],
            deadline: float,
            *,
            tags: bool,
        ) -> CommunityArt:
            value = super().lookup(artwork, owner, allowed, deadline, tags=tags)
            assert value is not None
            return replace(value, creator=99) if artwork == 100 else value

    service = Community(Feed(), ConflictingCreator())
    scope = admission_scope()
    page = service.page(scope, None, lambda: True)
    assert isinstance(page["items"], list)
    assert [card["artwork"] for card in page["items"]] == [110]
    with pytest.raises(CommunityError, match="^expired$"):
        service.media(scope, 100, None)
