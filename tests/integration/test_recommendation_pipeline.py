from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.recommendations import (
    PAGE_TTL,
    RecommendationOutdated,
    Recommendations,
    Scope,
    follower_count,
    model_versions,
    tag_names,
)
from discovery_core.social_gateway import SocialError, SocialGateway
from discovery_core.social_snapshots import SocialSnapshot
from gallery_fixture import DAY
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import FOLLOWED, OWNER, REACTED, credentials


def test_recommendations_use_provider_data_from_allowed_covers_and_pin_pages(
    tmp_path: Path,
) -> None:
    archive = archive_with_recommendations(tmp_path)
    called: list[str] = []
    denied = [False]
    now = [1.0]

    def route(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        if denied[0]:
            return httpx.Response(403)
        return recommendation_provider(request)

    gallery = ArchiveGallery(archive)
    service = Recommendations(
        gallery,
        SocialGateway(credentials, httpx.MockTransport(route)),
        clock=lambda: now[0],
    )
    snap = SocialSnapshot(
        owner=OWNER,
        generation="0" * 32,
        completed=0,
        followed=frozenset({FOLLOWED}),
        reacted=frozenset({REACTED}),
        names=frozenset({"legacy alias"}),
        works=3,
        reaction_counts={REACTED: 3},
    )
    scope = Scope(
        "daily-gallery", "approval", OWNER, snap.generation, GalleryWindow(DAY, "all"), ("PG",)
    )
    with service.running():
        assert not service.read(scope, "for-you", 0, None, True)[2]["ready"]
        assert not called
        service.begin(scope, snap, None, lambda: True)
        assert service.worker
        service.worker.join(timeout=8)
        first, has_next, status = service.read(scope, "for-you", 0, None, True)
        assert has_next and status["partial"] is True and status["ready"] is True
        assert first[0]["id"] == 3
        assert first[1]["id"] == 12
        assert any("image.getResources" in path for path in called)
        token = status["generation"]
        assert isinstance(token, str)
        emerging, more, _ = service.read(scope, "emerging", 0, token, True)
        assert [card["id"] for card in emerging] == [3, 12, 5]
        assert not more
        second, _, _ = service.read(scope, "for-you", 12, token, True)
        assert {card["id"] for card in first}.isdisjoint(card["id"] for card in second)
        assert len(first) + len(second) == 17
        evidence_ids = {3, 11, 12, 14}
        assert all(
            set(card)
            == {
                "id",
                "creator",
                "media_type",
                "hasMedia",
                "reactions",
                "works",
                "stats",
                "position",
            }
            | ({"indicator"} if card["id"] in evidence_ids else set())
            for card in first + second
        )
        assert first[0]["indicator"] == {
            "label": "Similar to your work",
            "reasons": [
                "Shared creative signals: luminous",
                "Matches your taste: luminous",
                "Uses a model found in 100% of your uploaded work",
                "New to you",
            ],
        }

        with archive.write() as db:
            db.execute("UPDATE metadata SET rating=16 WHERE id=3")
        filtered, _, _ = service.read(scope, "emerging", 0, token, True)
        assert [card["id"] for card in filtered] == [12, 5]
        for different in (
            replace(scope, owner=OWNER + 1),
            replace(scope, ratings=("PG-13",)),
            replace(scope, signal="1" * 32),
            replace(scope, approval="updated"),
            replace(scope, window=GalleryWindow(DAY, "morning")),
            replace(scope, window=GalleryWindow(DAY, "all", media_type="video")),
        ):
            with pytest.raises(RecommendationOutdated):
                service.read(different, "for-you", 12, token, False)

        before = len(called)
        denied[0] = True
        now[0] += 20
        service.begin(scope, snap, None, lambda: True)
        assert service.worker
        service.worker.join(timeout=8)
        assert len(called) == before + 1
        _, _, status = service.read(scope, "for-you", 0, token, False)
        assert status["generation"] == token and status["failed"] is True
        with pytest.raises(RecommendationOutdated):
            service.read(scope, "for-you", 12, None, False)
        now[0] += PAGE_TTL + 1
        assert not service.read(scope, "for-you", 0, None, True)[2]["ready"]
        with pytest.raises(RecommendationOutdated):
            service.read(scope, "for-you", 12, token, False)


def test_known_empty_and_zero_do_not_conflate_provider_denial() -> None:
    assert tag_names(None) is None and tag_names([]) == frozenset()
    assert follower_count(None, OWNER) is None
    assert follower_count({"id": OWNER, "stats": {"followerCountAllTime": 0}}, OWNER) == 0
    assert follower_count({"id": OWNER, "stats": {"followerCountAllTime": False}}, OWNER) is None
    assert model_versions([], 30) == ()
    assert model_versions(None, 30) is None
    with pytest.raises(SocialError):
        model_versions([{"imageId": 81, "detected": True, "modelVersionId": 281}], 30)
    with pytest.raises(SocialError):
        follower_count({"id": OWNER + 1, "stats": {"followerCountAllTime": 0}}, OWNER)
