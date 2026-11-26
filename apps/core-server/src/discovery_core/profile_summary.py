"""Typed owner-only profile analytics over provider-normalized activity."""

from collections.abc import Mapping
from typing import TypedDict

from .social_snapshots import SocialSnapshot

WORTH_FOLLOWING = 10
MAX_CREATORS = 20
REACTION_ORDER = ("Like", "Heart", "Laugh", "Cry", "Dislike")


class MixRow(TypedDict):
    reaction: str
    count: int
    percent: float


class CreatorRow(TypedDict):
    id: int
    name: str
    images: int
    following: bool


def reaction_mix(counts: Mapping[str, int]) -> list[MixRow]:
    values = [(label, counts.get(label, 0)) for label in REACTION_ORDER if counts.get(label, 0)]
    total = sum(count for _, count in values)
    if not total:
        return []
    exact = [1000 * count / total for _, count in values]
    rounded = [round(value) for value in exact]
    summit = max(range(len(exact)), key=exact.__getitem__)
    rounded[summit] += 1000 - sum(rounded)
    return [
        {"reaction": label, "count": count, "percent": weight / 10}
        for (label, count), weight in zip(values, rounded, strict=True)
    ]


def creator_rows(snap: SocialSnapshot) -> list[CreatorRow]:
    available = []
    for creator, count in snap.reaction_counts.items():
        name = snap.creator_names.get(creator)
        if name and creator != snap.owner:
            available.append((creator, count, name))
    available.sort(key=lambda entry: (-entry[1], entry[2].casefold(), entry[0]))
    return [
        {"id": creator, "name": name, "images": count, "following": creator in snap.followed}
        for creator, count, name in available
    ]


def profile_summary(snap: SocialSnapshot | None) -> dict[str, object]:
    if snap is None:
        return {"available": False}
    rows = creator_rows(snap)
    worth = [row for row in rows if not row["following"] and row["images"] >= WORTH_FOLLOWING]
    return {
        "available": True,
        "completed": snap.completed,
        "reactedWorks": snap.works,
        "followedCreators": len(snap.followed),
        "reactedCreators": len(snap.reacted),
        "reactionMix": reaction_mix(snap.reactions),
        "topCreators": rows[:MAX_CREATORS],
        "worthFollowing": worth[:MAX_CREATORS],
        "worthFollowingThreshold": WORTH_FOLLOWING,
        "previousImport": snap.works > 0 and not snap.reactions,
    }
