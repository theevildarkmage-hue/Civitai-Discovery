from discovery_core.profile_summary import profile_summary, reaction_mix
from discovery_core.social_snapshots import SocialSnapshot
from social_fixture import OWNER


def test_profile_metrics_separate_positive_follow_signals_and_reaction_mix() -> None:
    snap = SocialSnapshot(
        owner=OWNER,
        generation="0" * 32,
        completed=100,
        followed=frozenset({55}),
        reacted=frozenset({44, 55, 56}),
        names=frozenset({"aster", "birch", "cedar"}),
        works=43,
        reaction_counts={44: 12, 55: 18, 56: 9, OWNER: 3},
        creator_names={44: "Aster", 55: "Birch", 56: "Cedar", OWNER: "Self"},
        reactions={"Like": 17, "Heart": 15, "Dislike": 11},
    )
    result = profile_summary(snap)
    assert result["reactedWorks"] == 43 and result["followedCreators"] == 1
    assert result["worthFollowing"] == [
        {"id": 44, "name": "Aster", "images": 12, "following": False}
    ]
    assert result["reactionMix"] == reaction_mix(snap.reactions)
    assert sum(round(row["percent"] * 10) for row in reaction_mix(snap.reactions)) == 1000
    assert profile_summary(None) == {"available": False}
