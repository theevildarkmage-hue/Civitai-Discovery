"""Normalized account content preferences and a shared fail-closed presentation gate."""

from dataclasses import dataclass, field
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

MAX_ROWS = 150_000
EVIDENCE_TTL = 24 * 3600
ID_MAX = 9_007_199_254_740_991
ProviderID = Annotated[int, Field(gt=0, le=ID_MAX)]
SafeLabel = Annotated[str, Field(min_length=1, max_length=600)]


class ContentShape(ValueError):
    """A provider shape was incomplete, so it cannot replace a known mirror."""


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    owner: ProviderID
    generation: str = Field(pattern=r"^[a-f0-9]{32}$")
    imported_at: int = Field(ge=0)
    creators: frozenset[ProviderID]
    creator_names: frozenset[SafeLabel]
    unnamed_creator: bool
    images: frozenset[ProviderID]
    unknown_images: frozenset[ProviderID]
    implicit: frozenset[tuple[ProviderID, ProviderID]]
    tags: frozenset[ProviderID]
    tag_names: frozenset[SafeLabel]
    known_tags: frozenset[ProviderID]
    rating_tags: frozenset[tuple[ProviderID, ProviderID]]


@dataclass(frozen=True)
class ArtworkTags:
    ids: frozenset[int] = frozenset()
    names: frozenset[str] = frozenset()
    observed: int | None = None


@dataclass(frozen=True)
class Switches:
    accounts: bool = True
    images: bool = True
    tags: bool = True


@dataclass(frozen=True)
class Audience:
    rules: Rules | None
    switches: Switches
    exclusions: frozenset[int] = frozenset()
    evidence: dict[int, ArtworkTags] = field(default_factory=dict, repr=False)
    required: bool = False
    now: int | None = None
    delayed: frozenset[int] = frozenset()

    @classmethod
    def from_rules(
        cls,
        rules: Rules | None,
        switches: Switches,
        ceiling: int,
        evidence: dict[int, ArtworkTags],
        *,
        required: bool = False,
        now: int | None = None,
        delayed: frozenset[int] = frozenset(),
    ) -> Audience:
        if rules is None:
            return cls(None, switches, required=required)
        excluded = set(rules.unknown_images)
        if switches.images:
            excluded.update(rules.images)
        above = {tag for tag, level in rules.rating_tags if level > ceiling}
        excluded.update(
            artwork
            for artwork, tag in rules.implicit
            if tag not in rules.known_tags
            or tag in above
            or switches.tags
            and (switches.images or tag in rules.tags)
        )
        return cls(rules, switches, frozenset(excluded), evidence, required, now, delayed)

    @property
    def needs_tag_evidence(self) -> bool:
        return (
            self.rules is not None
            and self.switches.tags
            and bool(self.rules.tags or self.rules.tag_names)
        )

    def known(self, ident: int) -> ArtworkTags | None:
        evidence = self.evidence.get(ident)
        if (
            evidence is not None
            and self.now is not None
            and (evidence.observed is None or not 0 <= self.now - evidence.observed < EVIDENCE_TTL)
        ):
            return None
        return evidence

    def can_check(self, ident: int) -> bool:
        return self.known(ident) is None and ident not in self.delayed

    def allows(
        self, ident: int, creator_id: int | None, creator: str | None, *, skip_tags: bool = False
    ) -> bool:
        rules = self.rules
        if rules is None:
            return not self.required
        if ident in self.exclusions:
            return False
        if self.switches.accounts and (
            creator_id in rules.creators
            or (creator is not None and creator.casefold() in rules.creator_names)
            or (creator_id is None and rules.unnamed_creator)
        ):
            return False
        if self.needs_tag_evidence and not skip_tags:
            tags = self.known(ident)
            return (
                tags is not None
                and tags.ids.isdisjoint(rules.tags)
                and tags.names.isdisjoint(rules.tag_names)
            )
        return True


def _id(value: object) -> int:
    if type(value) is not int or not 0 < value <= ID_MAX:
        raise ContentShape("invalid-id")
    return value


def _label(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 200 or not value.isprintable():
        raise ContentShape("invalid-label")
    return value.strip().casefold() or None


def _rows(value: object) -> list[object]:
    if not isinstance(value, list) or len(value) > MAX_ROWS:
        raise ContentShape("incomplete-controls")
    return value


def _active(row: dict[object, object]) -> bool:
    hidden = row.get("hidden", True)
    if type(hidden) is not bool:
        raise ContentShape("invalid-rule")
    return hidden


def normalize_controls(raw: object, owner: int, generation: str, imported_at: int) -> Rules:
    if not isinstance(raw, dict) or raw.get("__v") not in (2, None):
        raise ContentShape("unsupported-controls")
    creators: set[int] = set()
    names: set[str] = set()
    unnamed = False
    for key in ("hiddenUsers", "blockedUsers", "blockedByUsers"):
        for row in _rows(raw.get(key)):
            if not isinstance(row, dict):
                raise ContentShape("invalid-creator")
            ident, name = _id(row.get("id")), _label(row.get("username"))
            if _active(row):
                creators.add(ident)
                if name is None:
                    unnamed = True
                else:
                    names.add(name)
    tags: set[int] = set()
    tag_names: set[str] = set()
    known: set[int] = set()
    ratings: set[tuple[int, int]] = set()
    for row in _rows(raw.get("hiddenTags")):
        if not isinstance(row, dict):
            raise ContentShape("invalid-tag")
        ident, name = _id(row.get("id")), _label(row.get("name"))
        known.add(ident)
        if rating := row.get("nsfwLevel"):
            ratings.add((ident, _id(rating)))
        if _active(row):
            tags.add(ident)
            if name:
                tag_names.add(name)
    direct: set[int] = set()
    unknown: set[int] = set()
    implicit: set[tuple[int, int]] = set()
    for separated, rows in (
        (False, _rows(raw.get("hiddenImages"))),
        (True, _rows(raw.get("hiddenImagesImplicit", []))),
    ):
        for row in rows:
            if not isinstance(row, dict):
                image = _id(row)
                (unknown if separated else direct).add(image)
                continue
            image = _id(row.get("id"))
            if not _active(row):
                continue
            tag = row.get("tagId")
            if tag is None:
                (unknown if separated else direct).add(image)
            else:
                try:
                    implicit.add((image, _id(tag)))
                except ContentShape:
                    unknown.add(image)
    return Rules(
        owner=owner,
        generation=generation,
        imported_at=imported_at,
        creators=frozenset(creators),
        creator_names=frozenset(names),
        unnamed_creator=unnamed,
        images=frozenset(direct),
        implicit=frozenset(implicit),
        unknown_images=frozenset(unknown),
        tags=frozenset(tags),
        tag_names=frozenset(tag_names),
        known_tags=frozenset(known),
        rating_tags=frozenset(ratings),
    )


def normalize_artwork_tags(raw: object) -> ArtworkTags | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 512:
        raise ContentShape("invalid-artwork-tags")
    tags: set[int] = set()
    names: set[str] = set()
    for row in raw:
        if not isinstance(row, dict):
            raise ContentShape("invalid-artwork-tag")
        ident, name = _id(row.get("id")), _label(row.get("name"))
        if name is None:
            raise ContentShape("invalid-artwork-tag")
        tags.add(ident)
        names.add(name)
    return ArtworkTags(frozenset(tags), frozenset(names))
