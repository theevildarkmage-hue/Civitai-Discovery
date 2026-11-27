"""Typed owner-only profile analytics over provider-normalized activity."""

from collections.abc import Callable, Mapping
from typing import TypedDict

from .social_snapshots import PublishedSocial, SocialProjection, SocialSnapshot

WORTH_FOLLOWING = 10
GALLERY_HEART = 5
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


def gallery_reaction_badges(
    snapshot: SocialProjection, targets: tuple[tuple[int, str, int | None], ...]
) -> dict[int, int]:
    # Legacy archives can lack creator IDs. Resolve only one unambiguous alias
    # from this owner's completed activity, never over a conflicting known ID.
    wanted = {name.casefold() for _, name, ident in targets if ident is None}
    aliases: dict[str, int | None] = {}
    if isinstance(snapshot, PublishedSocial):
        if wanted:
            aliases.update(snapshot.scan.display_aliases(snapshot.receipt, tuple(wanted)))
    else:
        for ident, name in snapshot.creator_names.items():
            key = name.casefold()
            if key in wanted:
                aliases[key] = None if key in aliases else ident
    result = {}
    for artwork, name, observed_id in targets:
        creator = observed_id if observed_id is not None else aliases.get(name.casefold())
        if creator is None or creator == snapshot.owner or creator in snapshot.followed:
            continue
        count = snapshot.creator_reactions(creator)
        if count >= GALLERY_HEART:
            result[artwork] = count
    return result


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


def worth_overview(
    snap: SocialProjection, eligible: Callable[[int, str], bool]
) -> tuple[list[CreatorRow], int]:
    if isinstance(snap, SocialSnapshot):
        rows = worth_creators(snap, eligible)
        return rows[:MAX_CREATORS], len(rows)
    return published_rows(snap, eligible, worth=True)


def published_rows(
    snap: PublishedSocial, eligible: Callable[[int, str], bool], *, worth: bool = False
) -> tuple[list[CreatorRow], int]:
    top: list[CreatorRow] = []
    count = 0
    stream = snap.scan.ordered_creators(
        snap.receipt, min_positive=WORTH_FOLLOWING if worth else None
    )
    try:
        for ident, name, works, following in stream:
            if not eligible(ident, name):
                continue
            count += 1
            if len(top) < MAX_CREATORS:
                top.append({"id": ident, "name": name, "images": works, "following": following})
            if not worth and len(top) == MAX_CREATORS:
                break
    finally:
        stream.close()
    return top, count


def profile_summary(
    snap: SocialProjection | None, eligible: Callable[[int, str], bool] = lambda *_: True
) -> dict[str, object]:
    if snap is None:
        return {"available": False}
    if isinstance(snap, PublishedSocial):
        rows, _ = published_rows(snap, eligible)
        reacted_creators = snap.receipt.creators
    else:
        daily_counts = snap.activity_creator_counts or snap.reaction_counts
        rows = creator_rows(snap, daily_counts, eligible)[:MAX_CREATORS]
        reacted_creators = len(snap.activity_creator_counts or snap.reacted)
    worth, worth_count = worth_overview(snap, eligible)
    return {
        "available": True,
        "completed": snap.completed,
        "reactedWorks": snap.works,
        "followedCreators": len(snap.followed),
        "reactedCreators": reacted_creators,
        "reactionMix": reaction_mix(snap.reactions),
        "topCreators": rows,
        "worthFollowing": worth,
        "worthFollowingCount": worth_count,
        "worthFollowingThreshold": WORTH_FOLLOWING,
        "previousImport": snap.works > 0 and not snap.reactions,
    }
