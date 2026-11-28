"""Replay synthetic recommendation evidence in the pinned, read-only v3.0.2 source."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TypedDict

REFERENCE = "6a4f87afa32cd92d824c54a5af802fdf2d01350b"

REACTIONS = (
    (("Heart", "Like"), ("heart-shape", "shared")),
    (("Heart",), ("heart-shape", "generic")),
    (("Heart",), ("heart-shape", "generic")),
    (("Like",), ("like-shape", "shared", "generic")),
    (("Like",), ("like-shape", "generic")),
    (("Like",), ("like-shape", "generic")),
    (("Laugh",), ("shared", "generic")),
    (("Cry",), ("shared", "generic")),
    (("Laugh", "Cry"), ("shared", "generic")),
    (("Dislike",), ("only-disliked", "shared")),
    (("Dislike",), ("only-disliked", "shared")),
    (("Dislike",), ("only-disliked", "shared")),
    ((), ("generic", "low-support")),
)
RECENT = tuple(
    (
        ("generic",)
        + (("distinctive",) if index <= 5 else ())
        + (("missing-baseline",) if 6 <= index <= 8 else ())
        + (("low-support",) if index >= 14 else ()),
        (98, 55) if index <= 3 else (98,) if index <= 12 else (),
    )
    for index in range(1, 16)
)
BASELINE = {"generic": 95, "distinctive": 5, "shared": 40, "heart-shape": 1, "like-shape": 10}
ARTWORK_TAGS = {
    101: ("generic", "heart-shape", "distinctive"),
    102: ("like-shape", "shared", "missing-baseline"),
    103: ("only-disliked", "low-support"),
    104: ("generic",),
}

RANK = (
    {
        "key": "alpha-similar",
        "artwork": 1,
        "works": 12,
        "quality": 8,
        "recent_match": 8,
        "model_share": 0.5,
        "followers": 999,
    },
    {
        "key": "beta-similar",
        "artwork": 2,
        "works": 99,
        "quality": 9,
        "reaction_match": 5,
        "recent_match": 3,
        "model_share": 0.1,
    },
    {
        "key": "old-friend",
        "artwork": 3,
        "works": 9,
        "quality": 3,
        "reaction_match": 7,
        "followed": True,
        "followers": 400,
    },
    {
        "key": "old-reaction",
        "artwork": 4,
        "works": 15,
        "quality": 2,
        "reaction_match": 3,
        "reacted": 5,
        "followers": 3,
    },
    {
        "key": "small-signal",
        "artwork": 5,
        "works": 80,
        "quality": 7,
        "reaction_match": 1,
        "followers": 999,
    },
    {
        "key": "alpha-new",
        "artwork": 6,
        "works": 40,
        "quality": 2,
        "reaction_match": 3,
        "followers": 1000,
    },
    {
        "key": "beta-new",
        "artwork": 7,
        "works": 40,
        "quality": 2,
        "reaction_match": 3,
        "followers": 1000,
    },
    {
        "key": "below-model-floor",
        "artwork": 8,
        "works": 10,
        "quality": 11,
        "recent_match": 4,
        "model_share": 0.09,
    },
    {
        "key": "seen-match",
        "artwork": 9,
        "works": 11,
        "quality": 6,
        "recent_match": 6,
        "model_share": 0.7,
        "seen": True,
        "followers": 10,
    },
    {"key": "fallback-dense", "artwork": 10, "works": 85, "quality": 8, "followers": 250},
    {"key": "fallback-light", "artwork": 11, "works": 2, "quality": 3, "followers": 0},
    {
        "key": "archived-friend",
        "artwork": 12,
        "works": 22,
        "quality": 15,
        "reacted": 14,
        "seen": True,
    },
    {
        "key": "person-own",
        "artwork": 13,
        "works": 6,
        "quality": 9,
        "reaction_match": 20,
        "recent_match": 0.2,
        "own": True,
        "followers": 5,
    },
    {"key": "fallback-unknown", "artwork": 14, "works": 14, "quality": 2},
)


class SeededCandidate(TypedDict):
    key: str
    artwork: int
    works: int
    quality: float
    reaction_match: float
    recent_match: float
    model_share: float
    followers: int | None
    followed: bool
    reacted: int
    seen: bool
    own: bool


def seeded_rank(seed: int) -> tuple[SeededCandidate, ...]:
    result: list[SeededCandidate] = []
    for artwork in range(1, 51):
        case = hashlib.sha256(f"{seed}:{artwork}".encode()).digest()
        result.append(
            {
                "key": "person-own" if artwork == 1 else f"creator-{artwork:03d}",
                "artwork": artwork,
                "works": (1, 4, 15, 20, 39, 50, 51, 85, 120)[case[0] % 9],
                "quality": (0.0, 1.5, 2.0, 9.0, 15.0)[case[1] % 5],
                "reaction_match": (0.0, 0.0, 0.25, 2.0, 8.0)[case[2] % 5],
                "recent_match": (0.0, 0.0, 0.2, 2.5, 9.0)[case[3] % 5],
                "model_share": (0.0, 0.09, 0.1, 0.25, 0.7)[case[4] % 5],
                "followers": (None, 0, 20, 499, 999, 1_000, 2_000)[case[5] % 7],
                "followed": case[6] % 7 == 0,
                "reacted": (0, 0, 0, 1, 5, 9)[case[7] % 6],
                "seen": case[8] % 3 == 0,
                "own": artwork == 1,
            }
        )
    return tuple(result)


def legacy_order(rows: Sequence[Mapping[str, object]], view: str) -> list[int]:
    import server

    names = {row["key"]: row["artwork"] for row in rows}
    art = {row["artwork"]: row for row in rows}

    class SyntheticArchive:
        def day_artist_keys(self, day):
            return [
                {
                    "key": row["key"],
                    "username": row["key"],
                    "imageCount": row["works"],
                    "representativeId": row["artwork"],
                }
                for row in rows
            ]

        def effective_representative_ids(self, day, hidden):
            return names

        def image_model_versions(self, ids):
            return {ident: {ident + 500} for ident in ids}

        def creator_quality_scores(self, day, hidden):
            return {row["key"]: row["quality"] for row in rows}

    class SyntheticTaste:
        def score_image_components(self, ids):
            return {
                ident: {
                    "reaction": art[ident].get("reaction_match", 0),
                    "recent": art[ident].get("recent_match", 0),
                }
                for ident in ids
                if art[ident].get("recent_match") or art[ident].get("reaction_match")
            }

        def recent_model_weights(self):
            return {ident + 500: row.get("model_share", 0) for ident, row in art.items()}

        def follower_counts(self, keys):
            return {key: art[names[key]].get("followers") for key in keys}

    class SyntheticSettings:
        def load(self):
            return {"hideHighVolumeCreators": False, "highVolumeThreshold": 50}

    server.SETTINGS = SyntheticSettings()
    server.TASTE = SyntheticTaste()
    server.HISTORY = SyntheticArchive()
    signals = {
        "followed": {row["key"] for row in rows if row.get("followed")},
        "reacted": {row["key"]: row["reacted"] for row in rows if row.get("reacted")},
    }
    order, total = server.day_view_order(
        "2024-11-03",
        view,
        "person-own",
        signals,
        seen={row["key"] for row in rows if row.get("seen")},
        archive=server.HISTORY,
    )
    assert total == len(order)
    return [names[key] for key in order]


def compute_seeded(source: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="discovery-v3-seeded-") as scratch:
        os.environ["CIVITAI_HISTORY_DATA_DIR"] = scratch
        os.environ["CAD_DISABLE_TELEMETRY"] = "1"
        sys.path.insert(0, str(source))
        cases = []
        for seed in (104729, 130363, 207073, 314159):
            rows = seeded_rank(seed)
            cases.append(
                {
                    "seed": seed,
                    "items": rows,
                    "forYou": legacy_order(rows, "foryou"),
                    "emerging": legacy_order(rows, "emerging"),
                }
            )
        return {"revision": REFERENCE, "cases": cases}


def compute(source: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="discovery-v3-rank-") as scratch:
        os.environ["CIVITAI_HISTORY_DATA_DIR"] = scratch
        os.environ["CAD_DISABLE_TELEMETRY"] = "1"
        sys.path.insert(0, str(source))
        from discovery.taste import TasteStore

        store = TasteStore(Path(scratch) / "rank-store")
        with store.connect() as db:
            for ident, (reactions, tags) in enumerate(REACTIONS, 1):
                db.execute(
                    "INSERT INTO reacted_images(image_id,first_observed_at,last_observed_at) VALUES(?, 'fixture','fixture')",
                    (ident,),
                )
                db.executemany(
                    "INSERT INTO reacted_reactions(image_id,reaction) VALUES(?,?)",
                    [(ident, reaction) for reaction in reactions],
                )
                db.executemany(
                    "INSERT INTO reacted_tags VALUES(?,?,?,'fixture')",
                    [(ident, index, tag) for index, tag in enumerate(tags, 1)],
                )
            for ident, (tags, models) in enumerate(RECENT, 201):
                db.execute("INSERT INTO recent_posts VALUES(?,'fixture')", (ident,))
                db.executemany(
                    "INSERT INTO recent_post_tags VALUES(?,?)", [(ident, x) for x in tags]
                )
                db.executemany(
                    "INSERT INTO recent_post_models VALUES(?,?)", [(ident, x) for x in models]
                )
            db.executemany(
                "INSERT INTO tag_baseline VALUES(?,?,?)",
                [(i, label, count) for i, (label, count) in enumerate(BASELINE.items(), 1)],
            )
            for ident, tags in ARTWORK_TAGS.items():
                db.executemany(
                    "INSERT INTO archive_image_tags(image_id,tag_name) VALUES(?,?)",
                    [(ident, tag) for tag in tags],
                )
            store._set_state(db, "baseline_images", 100)
        no_matches = tuple(
            {
                key: value
                for key, value in row.items()
                if key not in ("reaction_match", "recent_match")
            }
            for row in RANK
        )
        return {
            "revision": REFERENCE,
            "observations": REACTIONS,
            "recent": RECENT,
            "baseline": BASELINE,
            "sampled": 100,
            "artworkTags": ARTWORK_TAGS,
            "reactionWeights": store.tag_weights(),
            "recentWeights": store._recent_tag_stats()[0],
            "modelWeights": store.recent_model_weights(),
            "components": store.score_image_components(list(ARTWORK_TAGS)),
            "rankCandidates": RANK,
            "forYou": legacy_order(RANK, "foryou"),
            "emerging": legacy_order(RANK, "emerging"),
            "noMatchesOrder": legacy_order(no_matches, "foryou"),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pinned_source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seeded", action="store_true")
    arguments = parser.parse_args()
    replay = compute_seeded if arguments.seeded else compute
    arguments.output.write_text(
        json.dumps(replay(arguments.pinned_source.resolve()), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
