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


def test_profile_counts_dislike_only_creators_without_giving_them_follow_affinity() -> None:
    snap = SocialSnapshot(
        owner=OWNER,
        generation="a" * 32,
        completed=100,
        followed=frozenset({62}),
        reacted=frozenset({60, 61, 62}),
        names=frozenset({"oak", "ash", "cedar"}),
        works=45,
        reaction_counts={60: 10, 61: 9, 62: 11},
        activity_creator_counts={60: 10, 61: 9, 62: 11, 63: 15},
        creator_names={60: "Oak", 61: "Ash", 62: "Cedar", 63: "Pine"},
        reactions={"Heart": 30, "Dislike": 15},
    )
    profile = profile_summary(snap, lambda creator, _: creator != 62)
    assert profile["reactedCreators"] == 4
    assert profile["worthFollowingCount"] == 1
    assert profile["topCreators"] == [
        {"id": 63, "name": "Pine", "images": 15, "following": False},
        {"id": 60, "name": "Oak", "images": 10, "following": False},
        {"id": 61, "name": "Ash", "images": 9, "following": False},
    ]
    assert profile["worthFollowing"] == [
        {"id": 60, "name": "Oak", "images": 10, "following": False}
    ]
    mix = reaction_mix(snap.reactions)
    assert [entry["reaction"] for entry in mix] == ["Like", "Heart", "Laugh", "Cry", "Dislike"]
    assert [entry["percent"] for entry in mix] == [0, 66.7, 0, 0, 33.3]
