"""Normalize one bounded provider tag result without inferring an empty result."""

from .civitai_gateway import bounded_text
from .social_gateway import SocialError


def tag_names(data: object) -> frozenset[str] | None:
    if data is None:
        return None
    if not isinstance(data, list) or len(data) > 512:
        raise SocialError("tag-shape")
    tags: set[str] = set()
    for row in data:
        if not isinstance(row, dict) or (name := bounded_text(row.get("name"), 160)) is None:
            raise SocialError("tag-shape")
        if clean := name.strip().casefold():
            tags.add(clean)
    return frozenset(tags)
