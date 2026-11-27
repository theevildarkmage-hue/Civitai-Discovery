"""Deterministic legacy For You and Emerging ranking over already visible gallery covers."""

import math
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

EMERGING_FOLLOWERS = 1_000
PROLIFIC = 20
RECENT_MODEL_MIN_SHARE = 0.10
QUALITY_WEIGHTS = (1.0, 0.8, 0.6, 0.4, 0.2)
Lane = Literal["similar", "new", "familiar", "emerging"]


@dataclass(frozen=True)
class Candidate:
    key: str
    artwork: int
    works: int
    quality: float = 0.0
    reaction_match: float = 0.0
    recent_match: float = 0.0
    model_share: float = 0.0
    followers: int | None = None
    reacted: int = 0
    followed: bool = False
    own: bool = False
    seen: bool = False
    taste_tags: tuple[str, ...] = ()
    recent_tags: tuple[str, ...] = ()

    @property
    def familiar(self) -> bool:
        return self.followed or self.reacted > 0

    @property
    def small(self) -> bool:
        return self.followers is not None and 0 <= self.followers < EMERGING_FOLLOWERS

    @property
    def affinity(self) -> float:
        history = math.log1p(min(20, self.reacted)) / math.log(21)
        return max(0.65 if self.followed else 0.0, history)

    @property
    def volume_penalty(self) -> float:
        if self.works <= PROLIFIC:
            return 0.0
        return min(0.15, 0.04 * math.log2(self.works / PROLIFIC))


def recommendation_indicator(row: Candidate) -> dict[str, object] | None:
    """Explain known evidence for one representative, without changing its rank."""
    reasons = []
    if row.taste_tags:
        reasons.append("Matches your taste: " + ", ".join(row.taste_tags))
    affinity = (
        "You follow this artist"
        if row.followed
        else (f"You reacted to {row.reacted} of their images" if row.reacted else "New to you")
    )
    if row.recent_tags and row.model_share >= RECENT_MODEL_MIN_SHARE:
        label = "Similar to your work"
        reasons.insert(0, "Shared creative signals: " + ", ".join(row.recent_tags))
        reasons.extend(
            [
                f"Uses a model found in {round(row.model_share * 100)}% of your uploaded work",
                affinity,
            ]
        )
    elif row.familiar:
        label = "Familiar favorite"
        reasons.append(affinity)
    elif (row.taste_tags or row.recent_tags) and row.small and row.followers is not None:
        label = "Emerging match"
        if row.recent_tags:
            reasons.insert(0, "Shared creative signals: " + ", ".join(row.recent_tags))
        reasons.extend([f"Emerging creator · {row.followers:,} followers", affinity])
    elif row.taste_tags:
        label = "New match"
        reasons.append(affinity)
    else:
        return None
    return {"label": label, "reasons": reasons}


@dataclass(frozen=True)
class TasteObservation:
    tags: frozenset[str]
    reactions: frozenset[str]


def reaction_strength(reactions: frozenset[str]) -> float:
    if "Heart" in reactions:
        return 1.5
    if "Like" in reactions or not reactions:
        return 1.0
    return 0.8 if {"Laugh", "Cry"} & reactions else 0.0


def distinctive_reaction_tags(
    works: Iterable[TasteObservation], baseline: Mapping[str, int], sampled: int
) -> dict[str, float]:
    counts: Counter[str] = Counter()
    strengths: defaultdict[str, float] = defaultdict(float)
    total = 0.0
    for item in works:
        strength = reaction_strength(item.reactions)
        if strength == 0:
            continue
        total += strength
        counts.update(item.tags)
        for tag in item.tags:
            strengths[tag] += strength
    return distinctive_weights(total, strengths, counts, baseline, sampled)


def distinctive_weights(
    total: float,
    strengths: Mapping[str, float],
    counts: Mapping[str, int],
    baseline: Mapping[str, int],
    sampled: int,
) -> dict[str, float]:
    """Use one scoring equation for sampled and already committed historical evidence."""
    if total <= 0:
        return {}
    result = {}
    for name, weighted in strengths.items():
        if counts[name] < 3:
            continue
        share = weighted / total
        commonness = baseline.get(name, 0)
        lift = share * sampled / commonness if sampled > 0 and commonness > 0 else 1.0
        boost = min(3.0, 1.0 + math.log2(lift)) if lift > 1 else 1.0
        result[name] = share * boost
    return result


def creator_qualities(reactions: Mapping[str, Sequence[int]]) -> dict[str, float]:
    all_reactions = sum(sum(max(0, count) for count in row) for row in reactions.values())
    count = sum(len(row) for row in reactions.values())
    prior = all_reactions / count if count else 0.0
    result = {}
    for name, row in reactions.items():
        best = sorted((max(0, value) for value in row), reverse=True)[: len(QUALITY_WEIGHTS)]
        used = QUALITY_WEIGHTS[: len(best)]
        weighted = sum(value * weight for value, weight in zip(best, used, strict=True))
        result[name] = math.log1p((weighted + prior * 2) / (sum(used) + 2))
    return result


def space_prolific(rows: Sequence[Candidate]) -> list[Candidate]:
    regular = deque(index for index, row in enumerate(rows) if row.works <= PROLIFIC)
    pending = deque(range(len(rows)))
    used: set[int] = set()
    recent: deque[bool] = deque(maxlen=4)
    result = []
    while pending:
        index = pending.popleft()
        if index in used:
            continue
        prolific = rows[index].works > PROLIFIC
        if prolific and sum(recent) >= 2:
            while regular and (regular[0] < index or regular[0] in used):
                regular.popleft()
            if regular:
                chosen = regular.popleft()
                used.add(chosen)
                result.append(rows[chosen])
                recent.append(False)
                pending.appendleft(index)
                continue
        result.append(rows[index])
        recent.append(prolific)
    return result


def _normalize(
    rows: Sequence[Candidate],
    value: Callable[[Candidate], float],
    *,
    equal_positive: bool = False,
) -> Callable[[Candidate], float]:
    scores = [value(row) for row in rows]
    low, high = min(scores, default=0.0), max(scores, default=0.0)
    if high > low:
        return lambda row: (value(row) - low) / (high - low)
    equal = float(equal_positive and high > 0.0)
    return lambda _: equal


def _lane(row: Candidate) -> Literal["new", "familiar", "emerging"]:
    if row.familiar:
        return "familiar"
    return "emerging" if row.small else "new"


def _blend(buckets: Mapping[Lane, list[Candidate]], *, matched: bool) -> list[Candidate]:
    result: list[Candidate] = []
    for seen in (False, True):
        queues = {
            lane: deque(row for row in bucket if row.seen == seen)
            for lane, bucket in buckets.items()
        }
        group: list[Candidate] = []
        starting_lane: Lane = "similar" if matched else "new"
        sequence: tuple[Lane, ...] = (starting_lane, starting_lane, "familiar", "emerging")
        while any(queues.values()):
            for lane in sequence:
                if queues[lane]:
                    group.append(queues[lane].popleft())
                elif lane == "similar" and queues["new"]:
                    group.append(queues["new"].popleft())
            if (
                matched
                and queues["new"]
                and not any(queues[lane] for lane in ("similar", "familiar", "emerging"))
            ):
                group.append(queues["new"].popleft())
        result.extend(space_prolific(group))
    return result


def order_for_you(rows: Sequence[Candidate], *, emerging: bool = False) -> list[Candidate]:
    # Unknown or stale (normalized to None by the signal store) is not a low count.
    candidates = (
        [row for row in rows if row.small and not row.own and not row.followed]
        if emerging
        else rows
    )
    quality = _normalize(candidates, lambda row: row.quality)
    scored = [row for row in candidates if row.reaction_match > 0 or row.recent_match > 0]
    reaction = _normalize(scored, lambda row: row.reaction_match, equal_positive=True)
    recent = _normalize(scored, lambda row: row.recent_match, equal_positive=True)

    matched: dict[Lane, list[Candidate]] = {
        name: [] for name in ("similar", "new", "familiar", "emerging")
    }
    fallback: dict[Lane, list[Candidate]] = {name: [] for name in ("new", "familiar", "emerging")}
    own = []
    points: dict[str, float] = {}
    for row in candidates:
        if row.own:
            own.append(row)
            continue
        lane: Lane = _lane(row)
        quality_share = 0.05 * quality(row)
        if row.reaction_match <= 0 and row.recent_match <= 0:
            fallback[lane].append(row)
            points[row.key] = 0.55 * row.affinity + 0.45 * quality(row) - row.volume_penalty
            continue
        if row.recent_match > 0 and row.model_share >= RECENT_MODEL_MIN_SHARE:
            lane = "similar"
            fit = 0.55 * recent(row) + 0.30 * row.model_share + 0.10 * reaction(row)
        elif lane == "familiar":
            fit = 0.50 * reaction(row) + 0.20 * recent(row) + 0.25 * row.affinity
        else:
            fit = 0.60 * reaction(row) + 0.35 * recent(row)
        matched[lane].append(row)
        points[row.key] = fit + quality_share - row.volume_penalty
    for lane_rows in (*matched.values(), *fallback.values()):
        lane_rows.sort(key=lambda row: (-points[row.key], row.key))
    return _blend(matched, matched=True) + _blend(fallback, matched=False) + own
