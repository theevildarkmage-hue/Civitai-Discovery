from dataclasses import replace
from pathlib import Path

import pytest
from discovery_core.profile_reacted_tags import Observation, ProfileReactionTags
from discovery_core.social_gateway import SocialError
from social_fixture import OWNER


def tagged(ident: int) -> Observation:
    return Observation(ident, frozenset({"Heart"}), frozenset({"luminous"}))


def test_reaction_index_keeps_confirmed_empty_distinct_from_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "profile-reaction-tags.sqlite"
    store = ProfileReactionTags(path)
    start = store.begin(OWNER, 3, "a" * 32)
    unknown = Observation(2, frozenset({"Like"}), None)
    page = store.append(start, [tagged(1), unknown], "opaque")
    assert page.cursor == "opaque" and not page.complete
    assert store.summary(page).tagged == 1 and store.missing(page, 12) == (2,)
    with pytest.raises(SocialError, match="provider-cursor"):
        store.append(page, [tagged(3)], "opaque")
    assert store.summary(page).works == 2
    rebuilt = ProfileReactionTags(path)
    assert rebuilt.begin(OWNER, 3, start.generation) == page
    finished = rebuilt.append(page, [tagged(1), tagged(3)], None)
    rebuilt.fill(
        finished,
        [
            Observation(2, frozenset(), frozenset()),
            Observation(400, frozenset(), frozenset({"must not be admitted"})),
        ],
    )
    first = rebuilt.summary(finished)
    assert first.complete and first.works == first.tagged == 3
    assert first.counts == {"luminous": 2} and first.recent_reactions == {"Heart": 2, "Like": 1}
    assert rebuilt.missing(finished, 12) == ()
    with pytest.raises(SocialError, match="account-unavailable"):
        rebuilt.summary(replace(finished, owner=OWNER + 1))

    renewed = rebuilt.begin(OWNER, 3, "b" * 32)
    assert rebuilt.incremental(renewed)
    closed = rebuilt.append(
        renewed,
        [Observation(1, frozenset({"Heart"}), None), unknown],
        None,
    )
    second = rebuilt.summary(closed)
    assert second.works == second.tagged == 2 and second.counts == {"luminous": 1}
    with pytest.raises(SocialError, match="account-unavailable"):
        rebuilt.fill(finished, [tagged(10)])
    rebuilt.erase(OWNER)
    with pytest.raises(SocialError, match="account-unavailable"):
        rebuilt.summary(closed)
