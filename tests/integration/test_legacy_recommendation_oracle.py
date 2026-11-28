import json
import math
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from discovery_core.gallery_taste import (
    Candidate,
    TasteObservation,
    distinctive_reaction_tags,
    order_for_you,
)
from discovery_core.recommendations import recent_weights

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures/legacy-recommendation-golden.json"


def test_exact_pinned_v3_rank_order_on_seeded_creator_populations() -> None:
    oracle = json.loads(
        GOLDEN.with_name("legacy-seeded-rank-oracle.json").read_text(encoding="utf-8")
    )
    assert oracle["revision"] == "6a4f87afa32cd92d824c54a5af802fdf2d01350b"
    assert [case["seed"] for case in oracle["cases"]] == [104729, 130363, 207073, 314159]
    for case in oracle["cases"]:
        rows = [Candidate(**row) for row in case["items"]]
        assert len(rows) == 50
        for key, emerging in (("forYou", False), ("emerging", True)):
            assert [row.artwork for row in order_for_you(rows, emerging=emerging)] == case[key], (
                case["seed"],
                key,
            )


def test_same_mixed_reactions_recent_uploads_and_a_population_baseline() -> None:
    corpus = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert corpus["revision"] == "6a4f87afa32cd92d824c54a5af802fdf2d01350b"
    observations = [
        TasteObservation(frozenset(tags), frozenset(reactions))
        for reactions, tags in corpus["observations"]
    ]
    baseline = Counter(corpus["baseline"])
    expected = distinctive_reaction_tags(observations, baseline, corpus["sampled"])
    recent, models = recent_weights(
        [
            {"tags": [{"name": tag} for tag in tags], "modelVersionIds": versions}
            for tags, versions in corpus["recent"]
        ],
        baseline,
        corpus["sampled"],
    )
    assert expected == pytest.approx(corpus["reactionWeights"])
    assert recent == pytest.approx(corpus["recentWeights"])
    assert models == pytest.approx(
        {int(key): value for key, value in corpus["modelWeights"].items()}
    )
    assert "only-disliked" not in expected
    assert "generic" not in recent and "low-support" not in recent
    for ident, tags in corpus["artworkTags"].items():
        reaction = math.fsum(expected.get(tag, 0) for tag in tags)
        style = math.fsum(recent.get(tag, 0) for tag in tags)
        if (reaction, style) == (0, 0):
            assert ident not in corpus["components"]
        else:
            assert {"reaction": reaction, "recent": style} == pytest.approx(
                corpus["components"][ident]
            )


def test_exact_v3_slot_order_with_qualified_model_matches_ties_and_fallback() -> None:
    corpus = json.loads(GOLDEN.read_text(encoding="utf-8"))
    candidates = [Candidate(**row) for row in corpus["rankCandidates"]]
    assert [row.artwork for row in order_for_you(candidates)] == corpus["forYou"]
    assert [row.artwork for row in order_for_you(candidates, emerging=True)] == corpus["emerging"]
    fallback = [replace(row, reaction_match=0, recent_match=0) for row in candidates]
    assert [row.artwork for row in order_for_you(fallback)] == corpus["noMatchesOrder"]


@pytest.mark.parametrize(
    "case", ("similar", "familiar", "new", "emerging", "quality", "fallback", "volume-cap")
)
def test_lane_weights_and_quality_match_pinned_v3_edge_corpus(case: str) -> None:
    # Produced by the pinned v3 server.py day_view_order and balance_posting_volume
    # with synthetic archive and taste adapters, without starting v3 services.
    oracle = json.loads(
        GOLDEN.with_name("legacy-lane-weight-oracle.json").read_text(encoding="utf-8")
    )
    assert oracle["revision"] == "6a4f87afa32cd92d824c54a5af802fdf2d01350b"
    assert {entry["case"] for entry in oracle["cases"]} == {
        "similar",
        "familiar",
        "new",
        "emerging",
        "quality",
        "fallback",
        "volume-cap",
    }
    entry = next(item for item in oracle["cases"] if item["case"] == case)
    candidates = [Candidate(**item) for item in entry["items"]]
    result = order_for_you(candidates, emerging=entry["view"] == "emerging")
    assert [item.key for item in result] == entry["expected"], case
