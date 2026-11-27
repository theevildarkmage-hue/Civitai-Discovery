"""Typed owner-only profile analytics over provider-normalized activity."""

from collections.abc import Callable, Mapping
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
    values = [
        (label, counts.get(label, 0))
        for label in REACTION_ORDER
        if label != "Dislike" or counts.get(label, 0)
    ]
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


def creator_rows(
    snap: SocialSnapshot, counts: Mapping[int, int], eligible: Callable[[int, str], bool]
) -> list[CreatorRow]:
    available = []
    for creator, count in counts.items():
        name = snap.creator_names.get(creator)
        if name and creator != snap.owner and eligible(creator, name):
            available.append((creator, count, name))
    available.sort(key=lambda entry: (-entry[1], entry[2].casefold(), entry[0]))
    return [
        {"id": creator, "name": name, "images": count, "following": creator in snap.followed}
        for creator, count, name in available
    ]


def worth_creators(snap: SocialSnapshot, eligible: Callable[[int, str], bool]) -> list[CreatorRow]:
    return creator_rows(
        snap,
        {
            creator: count
            for creator, count in snap.reaction_counts.items()
            if creator not in snap.followed and count >= WORTH_FOLLOWING
        },
        eligible,
    )


def profile_summary(
    snap: SocialSnapshot | None, eligible: Callable[[int, str], bool] = lambda *_: True
) -> dict[str, object]:
    if snap is None:
        return {"available": False}
    daily_counts = snap.activity_creator_counts or snap.reaction_counts
    rows = creator_rows(snap, daily_counts, eligible)
    worth = worth_creators(snap, eligible)
    return {
        "available": True,
        "completed": snap.completed,
        "reactedWorks": snap.works,
        "followedCreators": len(snap.followed),
        "reactedCreators": len(snap.activity_creator_counts or snap.reacted),
        "reactionMix": reaction_mix(snap.reactions),
        "topCreators": rows[:MAX_CREATORS],
        "worthFollowing": worth[:MAX_CREATORS],
        "worthFollowingCount": len(worth),
        "worthFollowingThreshold": WORTH_FOLLOWING,
        "previousImport": snap.works > 0 and not snap.reactions,
    }
