"""Bounded detail projections from the selected, authorized Civitai artwork."""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import Event, Lock

from .archive import LEVELS, CoverageError, unix_milliseconds
from .card_metadata import CardTarget
from .civitai_gateway import bounded_int, bounded_text
from .content_policy import ArtworkTags, ContentShape, normalize_artwork_tags
from .listing_evidence import complete_reaction_count, observed_counts, observed_model
from .social_gateway import SocialError, SocialGateway


class FactsUnavailable(ValueError):
    pass


class FactsFiltered(ValueError):
    pass


@dataclass(frozen=True)
class ArtworkFacts:
    rating: int
    creator: int
    width: int | None
    height: int | None
    created_ms: int | None
    model: str | None
    reactions: int | None
    prompt: str | None
    negative: str | None
    linked_resources: tuple[str, ...]
    generation: tuple[tuple[str, str], ...]
    tags: ArtworkTags | None

    def projection(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "createdAt": self.created_ms,
            "model": self.model,
            "reactions": self.reactions,
            "prompt": self.prompt,
            "negativePrompt": self.negative,
            "resources": list(self.linked_resources),
            "generation": dict(self.generation),
            "tags": sorted(self.tags.names) if self.tags is not None else None,
        }


def _prompt(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(not c.isprintable() and c not in "\r\n\t" for c in text[:8193]):
        return None
    return text if len(text) <= 8192 else text[:8191] + "…"


def _dimension(value: object) -> int | None:
    count = bounded_int(value)
    return count if count is not None and count <= 32_768 else None


def _linked_resources(meta: dict[object, object]) -> tuple[str, ...]:
    raw = meta.get("resources") or meta.get("additionalResources")
    if not isinstance(raw, list):
        return ()
    labels = []
    for resource in raw[:24]:
        if not isinstance(resource, dict):
            continue
        name = bounded_text(resource.get("name") or resource.get("modelName"), 120)
        if name:
            labels.append(name)
    return tuple(dict.fromkeys(labels))


def _generation_parameters(meta: dict[object, object]) -> tuple[tuple[str, str], ...]:
    fields = []
    for key, label in (
        ("sampler", "Sampler"),
        ("steps", "Steps"),
        ("cfgScale", "CFG scale"),
        ("seed", "Seed"),
    ):
        value = meta.get(key, meta.get(label))
        if type(value) in (int, float):
            value = str(value)
        if shown := bounded_text(value, 80):
            fields.append((label, shown))
    return tuple(fields)


def normalize_facts(raw: object, target: CardTarget, tags: ArtworkTags | None) -> ArtworkFacts:
    artwork, expected_name, expected_creator = target
    if (
        not isinstance(raw, dict)
        or bounded_int(raw.get("id")) != artwork
        or not isinstance(author := raw.get("user"), dict)
        or (creator := bounded_int(author.get("id"))) is None
        or (expected_creator is not None and expected_creator != creator)
        or (username := bounded_text(author.get("username"), 200)) is None
        or username.casefold() != expected_name.casefold()
        or author.get("deletedAt")
        or raw.get("availability") != "Public"
        or raw.get("ingestion") != "Scanned"
        or raw.get("needsReview") is not None
        or raw.get("blockedFor")
        or (rating := bounded_int(raw.get("nsfwLevel"))) not in LEVELS.values()
    ):
        raise FactsUnavailable("Artwork details are unavailable.")
    metadata = raw.get("meta")
    meta: dict[object, object] = metadata if isinstance(metadata, dict) else {}
    if isinstance(inner := meta.get("meta"), dict):
        meta = inner
    stats = raw.get("stats")
    reactions = (
        bounded_int(stats.get("reactionCount"), zero=True) if isinstance(stats, dict) else None
    )
    try:
        created = unix_milliseconds(raw.get("createdAt"))
    except CoverageError:
        created = None
    assert rating is not None
    return ArtworkFacts(
        rating,
        creator,
        _dimension(raw.get("width")),
        _dimension(raw.get("height")),
        created,
        observed_model(raw.get("baseModel")) or observed_model(meta.get("Model")),
        reactions
        if reactions is not None
        else complete_reaction_count(observed_counts(stats, accrued=True)),
        _prompt(meta.get("prompt")),
        _prompt(meta.get("negativePrompt")),
        _linked_resources(meta),
        _generation_parameters(meta),
        tags,
    )


class ArtworkDetailService:
    def __init__(self, gateway: SocialGateway, clock: Callable[[], float] = time.monotonic):
        self.gateway = gateway
        self.clock = clock
        self.rate = Lock()
        self.starts: deque[float] = deque()

    def read(
        self,
        owner: int,
        target: CardTarget,
        allowed: Callable[[], bool],
        check: Callable[[ArtworkFacts], None],
        cached_tags: ArtworkTags | None,
    ) -> ArtworkFacts:
        with self.rate:
            now = self.clock()
            while self.starts and self.starts[0] <= now - 10:
                self.starts.popleft()
            if len(self.starts) >= 10:
                raise FactsUnavailable("Artwork details are temporarily busy. Try again.")
            self.starts.append(now)
        deadline, stop = time.monotonic() + 8, Event()
        try:
            raw = self.gateway.trait_batch(
                "image.get", (target[0],), owner, stop, deadline, allowed
            )
        except SocialError as error:
            raise FactsUnavailable("Artwork details could not be read. Try again.") from error
        # Do not initiate a second read for a rejected or invalid artwork.
        initial = normalize_facts(raw[0], target, cached_tags)
        check(initial)
        if cached_tags is not None:
            return initial
        try:
            tagged = self.gateway.trait_batch(
                "tag.getVotableTags", (target[0],), owner, stop, deadline, allowed
            )
            tags = normalize_artwork_tags(tagged[0])
        except SocialError, ContentShape:
            tags = None
        if not allowed():
            raise FactsUnavailable("Artwork details are unavailable.")
        return replace(initial, tags=tags)
