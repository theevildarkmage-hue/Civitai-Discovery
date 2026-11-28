import json
from dataclasses import replace
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.follower_counts import CREATOR_TTL, RETRY_TTL, FollowerCounts, follower_count
from discovery_core.recommendation_tags import RecommendationTags
from discovery_core.recommendations import (
    PAGE_TTL,
    Context,
    PlanView,
    RecommendationOutdated,
    Recommendations,
    Scope,
    model_versions,
    tag_names,
)
from discovery_core.social_gateway import SocialError, SocialGateway
from discovery_core.social_snapshots import SocialSnapshot
from gallery_fixture import DAY
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import FOLLOWED, OWNER, REACTED, credentials, envelope


def test_style_matching_day_over_one_batch_keeps_both_rankings_available(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    morning = Window.on(DAY, "morning")
    with archive.write() as db:
        db.executemany(
            UPSERT,
            [
                Artwork(
                    ident,
                    morning.start_ms + ident,
                    f"Artist {ident}",
                    500 + ident,
                    media_type="image",
                    rating=1,
                    reactions=ident,
                    availability="available",
                ).columns("ranking-fixture", 1)
                for ident in range(1, 151)
            ],
        )
    resources: list[int] = []

    def route(request: httpx.Request) -> httpx.Response:
        procedure = request.url.path.rsplit("/", 1)[-1].split(",")[0]
        if procedure not in {"tag.getVotableTags", "image.getResources", "user.getCreator"}:
            return recommendation_provider(request)
        entries = json.loads(request.url.params["input"])
        ids = [entry["json"]["id"] for entry in entries.values()]
        assert 1 <= len(ids) <= 12
        if procedure == "tag.getVotableTags":
            values: list[object] = [[{"name": "luminous"}] for _ in ids]
        elif procedure == "image.getResources":
            resources.extend(ids)
            values = [
                [{"imageId": ident, "detected": True, "modelVersionId": 555}] for ident in ids
            ]
        else:
            values = [{"id": ident, "stats": {"followerCountAllTime": 100}} for ident in ids]
        return httpx.Response(200, json=[envelope(value).json() for value in values])

    now = [100.0]

    def clock() -> float:
        return now[0]

    tags = RecommendationTags(tmp_path / "tags.sqlite", clock)
    service = Recommendations(
        ArchiveGallery(archive),
        SocialGateway(credentials, httpx.MockTransport(route)),
        FollowerCounts(tmp_path / "counts.sqlite", clock),
        clock=clock,
        tags=tags,
    )
    snapshot = SocialSnapshot(
        owner=OWNER,
        generation="a" * 32,
        completed=0,
        followed=frozenset(),
        reacted=frozenset(),
        names=frozenset(),
        works=0,
    )
    scope = Scope(
        "daily-gallery", "approved", OWNER, snapshot.generation, GalleryWindow(DAY, "all"), ("PG",)
    )
    views: tuple[PlanView, ...] = ("for-you", "emerging")
    with service.running():
        for resolved in (96, 150, 150):
            service.begin(scope, snapshot, None, lambda: True)
            worker = service.worker
            assert worker is not None
            worker.join(15)
            assert not worker.is_alive()
            assert len(resources) == resolved and len(set(resources)) == resolved
            for view in views:
                cards, _, status = service.read(scope, view, 0, None, True)
                assert status["ready"] is True and status["failed"] is False
                coverage = status["tagCoverage"]
                assert isinstance(coverage, dict) and coverage["pending"] == 150 - resolved
                assert status["modelPending"] == 0
                assert cards
            now[0] += 20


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
        FollowerCounts(tmp_path / "counts.sqlite", lambda: now[0]),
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
    for value in (-1, 0.1, float("nan"), float("inf"), 2**63, "12"):
        assert (
            follower_count({"id": OWNER, "stats": {"followerCountAllTime": value}}, OWNER) is None
        )


def test_recommendation_uses_only_fresh_count_but_retains_stale_observation(tmp_path: Path) -> None:
    gallery = ArchiveGallery(archive_with_recommendations(tmp_path))
    cover = next(
        row for row in gallery.covers(GalleryWindow(DAY, "all"), ("PG",)) if row.artwork == 3
    )
    now = [100.0 + CREATOR_TTL]
    counts = FollowerCounts(tmp_path / "counts.sqlite", lambda: now[0])
    assert cover.author == 702
    counts.record(OWNER, [(cover.author, cover.creator, 999)], 100)
    requests: list[str] = []

    def read(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("user.getCreator"):
            return recommendation_provider(request)
        requests.append(request.url.path)
        if len(requests) == 1:
            return httpx.Response(503)
        return httpx.Response(
            200, json=[envelope({"id": 702, "stats": {"followerCountAllTime": 0}}).json()]
        )

    context = Context(
        SocialGateway(credentials, httpx.MockTransport(read)), OWNER, Event(), lambda: True
    )
    assert context.cover_features((cover,), counts)[1] == {}
    assert counts.lookup(OWNER, (702,))[702].count == 999
    now[0] += RETRY_TTL - 1
    assert context.cover_features((cover,), counts)[1] == {}
    assert len(requests) == 1
    now[0] += 1
    assert context.cover_features((cover,), counts)[1] == {3: 0}
    assert len(requests) == 2
