from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.content_policy import Audience, Switches
from discovery_core.follower_counts import FollowerCounts
from discovery_core.modules import ModuleRegistry
from discovery_core.recommendations import PAGE_TTL, RecommendationOutdated, Recommendations, Scope
from discovery_core.social_gateway import SocialGateway
from discovery_core.social_snapshots import SocialSnapshot
from gallery_fixture import DAY
from recommendation_fixture import archive_with_recommendations, recommendation_provider
from social_fixture import FOLLOWED, OWNER, REACTED, credentials


def test_deferred_evidence_does_not_move_or_widen_an_existing_order(tmp_path: Path) -> None:
    archive = ArchiveGallery(archive_with_recommendations(tmp_path))
    calls: list[str] = []
    now = [1.0]

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return recommendation_provider(request)

    service = Recommendations(
        archive,
        SocialGateway(credentials, httpx.MockTransport(provider)),
        FollowerCounts(tmp_path / "creator-counts.sqlite", lambda: now[0]),
        clock=lambda: now[0],
    )
    signals = SocialSnapshot(
        owner=OWNER,
        generation="1" * 32,
        completed=0,
        followed=frozenset({FOLLOWED}),
        reacted=frozenset({REACTED}),
        names=frozenset(),
        works=3,
        reaction_counts={REACTED: 3},
    )
    audience = Audience(None, Switches())
    original = GalleryWindow(DAY, "all", audience=audience, policy_key="evidence one")
    scope = Scope(
        "daily-gallery",
        "approval",
        OWNER,
        signals.generation,
        ModuleRegistry._ranking_window(original),
        ("PG",),
        original.policy_key,
    )
    with service.running():
        service.prepare_preview(scope, signals, None, frozenset())
        first, has_next, state = service.read(scope, "for-you", 0, None, True)
        assert len(first) == 12 and has_next and state["provisional"] is True
        assert not calls
        token = state["generation"]
        assert isinstance(token, str)
        advanced = service.read(scope, "for-you", 12, token, False)[0]
        second_window = replace(original, media_type="image")
        second_scope = replace(scope, window=ModuleRegistry._ranking_window(second_window))
        service.prepare_preview(second_scope, signals, None, frozenset())
        other_state = service.read(second_scope, "for-you", 0, None, True)[2]
        assert other_state["generation"] != token
        assert not calls

        updated = replace(
            original,
            policy_key="evidence two",
            audience=replace(audience, exclusions=frozenset({int(str(first[0]["id"]))})),
        )
        fresh_scope = replace(
            scope, window=ModuleRegistry._ranking_window(updated), projection=updated.policy_key
        )
        assert scope == fresh_scope
        current, _, current_state = service.read(fresh_scope, "for-you", 0, token, False)
        assert current == first[1:]
        assert current_state["countsAtStart"] is True
        assert service.read(fresh_scope, "for-you", 12, token, False)[0] == advanced
        with pytest.raises(RecommendationOutdated):
            service.read(second_scope, "for-you", 0, token, False)
        changed_policy = replace(updated, audience=replace(audience, switches=Switches(False)))
        with pytest.raises(RecommendationOutdated):
            service.read(
                replace(scope, window=ModuleRegistry._ranking_window(changed_policy)),
                "for-you",
                0,
                token,
                False,
            )

        service.begin(fresh_scope, signals, None, lambda: True)
        assert service.worker is not None
        service.worker.join(timeout=8)
        assert not service.worker.is_alive()
        assert calls
        _, _, newest = service.read(fresh_scope, "for-you", 0, None, True)
        assert newest["ready"] is True and newest["generation"] != token
        assert service.read(fresh_scope, "for-you", 0, token, False)[0] == current
        now[0] += PAGE_TTL + 1
        with pytest.raises(RecommendationOutdated):
            service.read(fresh_scope, "for-you", 0, token, False)
