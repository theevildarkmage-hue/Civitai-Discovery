from discovery_core.gallery_taste import (
    Candidate,
    TasteObservation,
    creator_qualities,
    distinctive_reaction_tags,
    order_for_you,
    recommendation_indicator,
    space_prolific,
)


def test_indicator_uses_only_known_representative_evidence() -> None:
    assert recommendation_indicator(Candidate("unknown", 1, 1)) is None
    assert recommendation_indicator(Candidate("small", 2, 1, followers=0)) is None
    assert recommendation_indicator(Candidate("followed", 3, 1, followed=True)) == {
        "label": "Familiar favorite",
        "reasons": ["You follow this artist"],
    }
    assert recommendation_indicator(
        Candidate("small-match", 4, 1, followers=0, taste_tags=("blue",))
    ) == {
        "label": "Emerging match",
        "reasons": ["Matches your taste: blue", "Emerging creator · 0 followers", "New to you"],
    }
    assert recommendation_indicator(Candidate("unknown-match", 5, 1, taste_tags=("blue",))) == {
        "label": "New match",
        "reasons": ["Matches your taste: blue", "New to you"],
    }
    assert recommendation_indicator(
        Candidate("similar", 6, 1, followed=True, recent_tags=("sun",), model_share=0.1)
    ) == {
        "label": "Similar to your work",
        "reasons": [
            "Shared creative signals: sun",
            "Uses a model found in 10% of your uploaded work",
            "You follow this artist",
        ],
    }


def test_hearts_outweigh_likes_and_dislikes_never_train_taste() -> None:
    observations = [
        TasteObservation(frozenset({tag}), frozenset({reaction}))
        for tag, reaction in (
            ("heart-tag", "Heart"),
            ("like-tag", "Like"),
            ("disliked-tag", "Dislike"),
        )
        for _ in range(3)
    ]
    weights = distinctive_reaction_tags(observations, {}, 0)
    assert weights == {"heart-tag": 0.6, "like-tag": 0.4}
    lifted = distinctive_reaction_tags(observations, {"heart-tag": 1, "like-tag": 50}, 100)
    assert lifted["heart-tag"] == 3 * weights["heart-tag"]
    assert lifted["like-tag"] == weights["like-tag"]
    assert distinctive_reaction_tags(observations[:2], {}, 0) == {}


def test_high_quality_representatives_beat_raw_posting_volume() -> None:
    reactions = {"strongset": (24, 20, 18, 16, 12), "volume": (3,) * 100}
    assert sum(reactions["strongset"]) < sum(reactions["volume"])
    qualities = creator_qualities(reactions)
    assert qualities["strongset"] > qualities["volume"]
    rows = [
        Candidate("volume", 2, 100, qualities["volume"], reaction_match=1, followers=5000),
        Candidate("strongset", 1, 5, qualities["strongset"], reaction_match=1, followers=5000),
    ]
    assert [row.key for row in order_for_you(rows)] == ["strongset", "volume"]


def test_prolific_spacing_preserves_full_membership_and_order_within_lanes() -> None:
    heavy = [Candidate(f"heavy-{index}", index, 100) for index in range(1, 7)]
    regular = [Candidate(f"regular-{index}", index, 5) for index in range(7, 15)]
    spaced = space_prolific(heavy + regular)
    assert set(spaced) == set(heavy + regular)
    assert [row for row in spaced if row.works > 20] == heavy
    assert [row for row in spaced if row.works <= 20] == regular
    assert all(
        sum(row.works > 20 for row in spaced[start : start + 5]) <= 2
        for start in range(len(spaced) - 4)
    )
    assert space_prolific(heavy) == heavy


def test_taste_lanes_blend_unseen_then_seen_and_keep_unknown_followers_distinct() -> None:
    rows = [
        Candidate("own", 10, 10, recent_match=8, model_share=0.8, followers=1, own=True),
        Candidate("familiar", 11, 10, reaction_match=1, reacted=5),
        Candidate("emerging", 12, 10, reaction_match=2.5, followers=16),
        Candidate("new", 13, 10, reaction_match=2, followers=1000),
        Candidate("unknown", 14, 10, reaction_match=3),
        Candidate("similar", 15, 10, recent_match=3, model_share=0.2, followers=10),
        Candidate("seen", 16, 10, recent_match=4, model_share=0.15, seen=True, followers=19),
        Candidate("no-match", 17, 10, followers=0),
        Candidate("followed", 18, 10, reaction_match=5, followed=True, followers=10),
    ]
    personal_ids = [row.artwork for row in order_for_you(rows)]
    assert personal_ids[:4] == [15, 14, 18, 12]
    assert personal_ids[-3:] == [16, 17, 10]
    eligible = [row.artwork for row in order_for_you(rows, emerging=True)]
    assert eligible == [15, 12, 16, 17]


def test_fallback_uses_quality_affinity_and_keeps_a_stable_name_tiebreak() -> None:
    rows = [
        Candidate("broad", 1, 8, quality=4),
        Candidate("candle", 2, 4, quality=4),
        Candidate("aged", 3, 5, quality=2, seen=True),
        Candidate("liked", 4, 5, quality=2, reacted=3),
        Candidate("young", 5, 5, quality=2, followers=40),
    ]
    assert [row.key for row in order_for_you(rows)] == [
        "broad",
        "candle",
        "liked",
        "young",
        "aged",
    ]
