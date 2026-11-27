from dataclasses import replace

import pytest
from community_notice_fixture import SCOPE, Feed, Metadata, row
from discovery_core.community import PAGE, Community
from discovery_core.community_wire import CommunityError


def test_notice_uses_current_content_and_media_rules_without_admitting_new_art() -> None:
    feed = Feed()
    service = Community(feed, Metadata())
    assert service.page(SCOPE, None, lambda: True)["more"] == "100"
    original = service.pages[SCOPE.app]
    feed.rows[None] = ([row(9, 26), row(10, 26), row(11, 26), row(1), row(12), row(13, 20)], None)
    assert service.notice(SCOPE, "image", lambda: True) == {
        "state": "ready",
        "count": 2,
        "capped": False,
        "restored": True,
    }
    assert service.notice(SCOPE, "video", lambda: True) == {
        "state": "ready",
        "count": 1,
        "capped": False,
        "restored": False,
    }
    assert service.pages[SCOPE.app] is original
    with pytest.raises(CommunityError):
        service.media(SCOPE, 9, None)
    with pytest.raises(CommunityError):
        service.notice(replace(SCOPE, owner=8), "all", lambda: True)
    with pytest.raises(CommunityError):
        service.notice(SCOPE, "all", lambda: False)
    feed.stale = True
    with pytest.raises(CommunityError):
        service.notice(SCOPE, "all", lambda: True)
    assert service.pages[SCOPE.app] is original
    assert service.page(SCOPE, "100", lambda: True, append=True)["items"] == [
        {
            "artwork": 2,
            "creator": "Creator 2",
            "creatorId": 102,
            "media": "image",
            "createdDay": None,
            "models": ("Unknown",),
            "recommender": "Fixture member",
            "submittedAt": "2024-11-22T12:00:00+00:00",
        }
    ]


def test_notice_counts_at_most_four_pages_and_discards_a_superseded_baseline() -> None:
    feed = Feed()
    service = Community(feed, Metadata())
    service.page(SCOPE, None, lambda: True)
    feed.rows = {
        cursor: ([row(1000 + PAGE * page + i, 26) for i in range(PAGE)], str(500 - page))
        for page, cursor in enumerate((None, "500", "499", "498"))
    }
    feed.calls.clear()
    result = service.notice(SCOPE, "all", lambda: True)
    assert result == {"state": "ready", "count": 4 * PAGE, "capped": True, "restored": False}
    assert feed.calls == [None, "500", "499", "498"]

    def replace_baseline() -> None:
        service.page(SCOPE, None, lambda: True)

    feed.on_feed = replace_baseline
    with pytest.raises(CommunityError):
        service.notice(SCOPE, "all", lambda: True)
