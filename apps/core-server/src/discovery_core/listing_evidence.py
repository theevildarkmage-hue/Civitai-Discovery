"""Normalize public archive evidence before it can enter durable metadata."""

from .gallery_models import model_labels

COUNT_LIMIT = 2**31 - 1
REACTION_KEYS = ("likeCount", "heartCount", "laughCount", "cryCount")
PUBLIC_STAT_KEYS = (*REACTION_KEYS, "commentCount", "collectedCount", "dislikeCount")


def observed_counts(raw: object, *, accrued: bool) -> dict[str, int]:
    """Do not equate omitted or invalid upstream fields with a zero count."""
    if not isinstance(raw, dict):
        return {}
    valid: dict[str, int] = {}
    for key in PUBLIC_STAT_KEYS:
        name = key + "AllTime" if accrued else key
        count = raw.get(name)
        if type(count) is int and 0 <= count <= COUNT_LIMIT:
            valid[key] = count
    return valid


def complete_reaction_count(counts: dict[str, int]) -> int | None:
    if not set(REACTION_KEYS).issubset(counts):
        return None
    return sum(counts[key] for key in REACTION_KEYS)


def observed_hash(raw: object) -> str | None:
    if not isinstance(raw, str) or len(raw) > 512:
        return None
    value = raw.strip()
    return value if value and value.isprintable() and not any(c.isspace() for c in value) else None


def observed_model(raw: object) -> str | None:
    """Accept distinct explicit labels or an unambiguous legacy concatenation."""
    possible = raw if isinstance(raw, (tuple, list)) else (raw,)
    if len(possible) > 16:
        return None
    labels: dict[str, None] = {}
    for candidate in possible:
        if isinstance(candidate, str):
            for label in model_labels(candidate):
                labels[label] = None
    joined = " | ".join(labels)
    return joined if 0 < len(joined) <= 200 else None
