import json
from contextlib import nullcontext
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.comparison_baseline import ComparisonBaseline
from discovery_core.follower_counts import FollowerCounts
from discovery_core.gallery_taste import (
    TasteObservation,
    distinctive_reaction_tags,
    distinctive_weights,
)
from discovery_core.profile_reacted_tags import Observation, ProfileReactionTags
from discovery_core.profile_uploads import ProfileUploads, Upload
from discovery_core.recommendations import (
    Context,
    Recommendations,
    Scope,
    comparison_evidence,
    prepare_candidates,
)
from discovery_core.social_gateway import PAGE_SIZE, SocialGateway
from discovery_core.social_snapshots import SocialSnapshot
from gallery_fixture import DAY
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import OWNER, credentials, envelope, reacted_work


def test_preparation_reuses_the_owner_bound_completed_reaction_scan(tmp_path: Path) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    store = ProfileReactionTags(tmp_path / "shared.sqlite")
    scope = Scope("daily-gallery", "proof", OWNER, "1" * 32, GalleryWindow(DAY, "all"), ("PG",))
    begin = store.begin(OWNER, 1, scope.signal)
    history = [
        Observation(
            1_000 + i,
            frozenset({"Dislike" if i >= 202 else "Heart" if i % 2 else "Laugh"}),
            frozenset({"luminous" if 195 <= i < 202 else "ubiquitous"}),
        )
        for i in range(205)
    ]
    for start in range(0, len(history), PAGE_SIZE):
        finish = start + PAGE_SIZE
        begin = store.append(
            begin, history[start:finish], finish if finish < len(history) else None
        )
        if finish < len(history):
            assert store.ranking_tally(OWNER, 1, scope.signal) is None

    assert store.ranking_tally(OWNER + 1, 1, scope.signal) is None
    assert store.ranking_tally(OWNER, 3, scope.signal) is None
    assert store.ranking_tally(OWNER, 1, "2" * 32) is None
    recovered = ProfileReactionTags(store.path)
    tally = recovered.ranking_tally(OWNER, 1, scope.signal)
    assert tally is not None and tally.support["luminous"] == 7
    weights = distinctive_weights(tally.total, tally.weights, tally.support, {}, 0)
    assert weights == pytest.approx(
        distinctive_reaction_tags(
            [TasteObservation(work.tags or frozenset(), work.reactions) for work in history], {}, 0
        )
    )

    requests: list[str] = []

    def send(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path.endswith("image.getInfinite"):
            body = json.loads(request.url.params["input"])["json"]
            assert "reactions" not in body
        return recommendation_provider(request)

    context = Context(
        SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
    )
    snap = SocialSnapshot(
        owner=OWNER,
        generation=scope.signal,
        completed=0,
        followed=frozenset(),
        reacted=frozenset(),
        names=frozenset(),
        works=205,
    )
    candidates, _ = prepare_candidates(
        archive.covers(scope.window, scope.ratings),
        archive,
        context,
        FollowerCounts(tmp_path / "followers.sqlite"),
        scope,
        snap,
        None,
        frozenset(),
        history=recovered,
    )
    own_match = next(row for row in candidates if row.artwork == 3)
    assert own_match.taste_tags == ("luminous",)
    assert own_match.reaction_match == pytest.approx(weights["luminous"])
    assert requests.count("/api/trpc/image.getInfinite") == 2


def test_reuses_full_upload_support_and_model_share_without_relisting(tmp_path: Path) -> None:
    store = ProfileUploads(tmp_path / "uploads.sqlite")
    scan = store.begin(OWNER, 1)
    works = [
        Upload(
            1_000 + i, None, ("luminous",) if i < 30 else ("generic",), (555,) if i < 30 else (556,)
        )
        for i in range(205)
    ]
    for start in range(0, len(works), PAGE_SIZE):
        finish = start + PAGE_SIZE
        scan = store.append(scan, works[start:finish], finish if finish < len(works) else None)
        if finish < len(works):
            assert store.ranking_tally(OWNER, 1) is None
    assert store.ranking_tally(OWNER + 1, 1) is None
    assert store.ranking_tally(OWNER, 2) is None
    result = ProfileUploads(store.path).ranking_tally(OWNER, 1)
    assert result is not None and result.total == 205 and not result.partial
    assert result.tags["luminous"] == 30 and result.models[555] == 30

    def send(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("image.getInfinite"):
            body = json.loads(request.url.params["input"])["json"]
            assert "userId" not in body
        return recommendation_provider(request)

    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    scope = Scope("daily-gallery", "proof", OWNER, "1" * 32, GalleryWindow(DAY, "all"), ("PG",))
    context = Context(
        SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
    )
    signals = SocialSnapshot(
        owner=OWNER,
        generation=scope.signal,
        completed=0,
        followed=frozenset(),
        reacted=frozenset(),
        names=frozenset(),
        works=3,
    )
    rows, _ = prepare_candidates(
        archive.covers(scope.window, scope.ratings),
        archive,
        context,
        FollowerCounts(tmp_path / "followers.sqlite"),
        scope,
        signals,
        None,
        frozenset(),
        uploads=store,
    )
    match = next(row for row in rows if row.artwork == 3)
    assert match.recent_tags == ("luminous",)
    assert match.model_share == pytest.approx(30 / 205)


def test_gallery_collects_its_own_history_and_retries_only_the_unfinished_cursor(
    tmp_path: Path,
) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    store = ProfileReactionTags(tmp_path / "activity.sqlite")
    scope = Scope("daily-gallery", "proof", OWNER, "1" * 32, GalleryWindow(DAY, "all"), ("PG",))
    signals = SocialSnapshot(
        owner=OWNER,
        generation=scope.signal,
        completed=0,
        followed=frozenset(),
        reacted=frozenset(),
        names=frozenset(),
        works=103,
    )
    cursors: list[str | None] = []
    outage = True
    now = [1.0]

    def send(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("image.getInfinite"):
            body = json.loads(request.url.params["input"])["json"]
            if "reactions" in body:
                assert body["limit"] == 100 and body["browsingLevel"] == 1
                cursor = body.get("cursor")
                cursors.append(cursor)
                if cursor is None:
                    return envelope(
                        {
                            "items": [{**reacted_work(i), "tags": []} for i in range(1000, 1100)],
                            "nextCursor": "older",
                        }
                    )
                assert cursor == "older"
                if outage:
                    return httpx.Response(503)
                return envelope(
                    {
                        "items": [
                            {**reacted_work(i), "tags": [{"name": "luminous"}]}
                            for i in range(1100, 1103)
                        ],
                        "nextCursor": None,
                    }
                )
        return recommendation_provider(request)

    service = Recommendations(
        archive,
        SocialGateway(credentials, httpx.MockTransport(send)),
        FollowerCounts(tmp_path / "creator-counts.sqlite"),
        clock=lambda: now[0],
        history=store,
    )
    with service.running():
        service.begin(scope, signals, None, lambda: True)
        assert service.worker is not None
        service.worker.join(timeout=10)
        assert not service.worker.is_alive()
        assert store.ranking_tally(OWNER, 1, scope.signal) is None
        partial = store.ranking_tally(OWNER, 1, scope.signal, include_partial=True)
        assert partial is not None and partial.partial and partial.total == 150
        assert cursors[0] is None and "older" in cursors

        outage = False
        now[0] += 20
        service.begin(scope, signals, None, lambda: True)
        assert service.worker is not None
        service.worker.join(timeout=10)
        assert not service.worker.is_alive()
        complete = store.ranking_tally(OWNER, 1, scope.signal)
        assert complete is not None and complete.support["luminous"] == 3
        assert cursors.count(None) == 1 and cursors[-1] == "older"
        first, _, state = service.read(scope, "for-you", 0, None, True)
        assert state["ready"] is True
        chosen = next(row for row in first if row["id"] == 3)
        indicator = chosen["indicator"]
        assert (
            isinstance(indicator, dict) and "Matches your taste: luminous" in indicator["reasons"]
        )


def test_population_baseline_grows_across_a_replayed_sample_and_survives_outage(
    tmp_path: Path,
) -> None:
    path = tmp_path / "population.sqlite"
    observed: list[int] = []
    refresh = False
    down = False

    def send(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.url.params["input"])["json"]
        assert body["limit"] == 100 and body["browsingLevel"] == 1
        page = int(body.get("cursor", 0))
        observed.append(page)
        if down:
            return httpx.Response(503)
        ident = 11 if refresh and page == 9 else page + 1
        return envelope(
            {
                "items": [{"id": ident, "tags": [{"name": "frequent"}] if ident % 2 else []}],
                "nextCursor": page + 1,
            }
        )

    def collect(generation: str | None = None) -> tuple[dict[str, int], int, bool]:
        context = Context(
            SocialGateway(credentials, httpx.MockTransport(send)), OWNER, Event(), lambda: True
        )
        return comparison_evidence(context, 1, ComparisonBaseline(path), nullcontext, generation)

    assert collect() == ({"frequent": 5}, 10, False)
    assert observed == list(range(10))
    refresh = True
    assert collect("1" * 32) == ({"frequent": 6}, 11, False)
    assert observed == list(range(10)) * 2
    assert collect("1" * 32) == ({"frequent": 6}, 11, False)
    assert observed == list(range(10)) * 2
    down = True
    assert collect() == ({"frequent": 6}, 11, True)
    assert ComparisonBaseline(path).read(OWNER + 1, 1) is None
    assert ComparisonBaseline(path).read(OWNER, 2) is None
    ComparisonBaseline(path).erase(OWNER)
    assert ComparisonBaseline(path).read(OWNER, 1) is None


def test_collector_contention_and_owner_retirement_do_not_reopen_private_listings(
    tmp_path: Path,
) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    history = ProfileReactionTags(tmp_path / "history.sqlite")
    uploads = ProfileUploads(tmp_path / "uploads.sqlite")
    baseline = ComparisonBaseline(tmp_path / "population.sqlite")
    scope = Scope("daily-gallery", "proof", OWNER, "1" * 32, GalleryWindow(DAY, "all"), ("PG",))
    signals = SocialSnapshot(
        owner=OWNER,
        generation=scope.signal,
        completed=0,
        followed=frozenset(),
        reacted=frozenset(),
        names=frozenset(),
        works=3,
    )
    placed = Event()
    release = Event()
    queries: list[str] = []
    now = [1.0]

    def send(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("image.getInfinite"):
            body = json.loads(request.url.params["input"])["json"]
            if "reactions" in body:
                queries.append("history")
                placed.set()
                assert release.wait(5)
                return envelope({"items": [reacted_work(200)], "nextCursor": None})
            if "userId" in body:
                queries.append("uploads")
        return recommendation_provider(request)

    service = Recommendations(
        archive,
        SocialGateway(credentials, httpx.MockTransport(send)),
        FollowerCounts(tmp_path / "followers.sqlite"),
        clock=lambda: now[0],
        history=history,
        uploads=uploads,
        baseline=baseline,
    )
    with service.running():
        with history.jobs.collecting(), uploads.jobs.collecting():
            service.begin(scope, signals, None, lambda: True)
            assert service.worker is not None
            service.worker.join(timeout=8)
            assert not service.worker.is_alive()
        assert not queries
        assert service.status(scope, "for-you")["partial"] is True
        now[0] += 20
        service.begin(scope, signals, None, lambda: True)
        try:
            assert placed.wait(5)
            service.erase(OWNER)
            history.erase(OWNER)
            uploads.erase(OWNER)
        finally:
            release.set()
        assert service.worker is not None
        service.worker.join(timeout=8)
        assert not service.worker.is_alive()
        assert queries == ["history"]
        assert history.ranking_tally(OWNER, 1, scope.signal, include_partial=True) is None
        assert uploads.ranking_tally(OWNER, 1, include_partial=True) is None
        assert baseline.read(OWNER, 1) is None
        assert service.status(scope, "for-you")["ready"] is False
