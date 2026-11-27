"""Collect owner-authorized reacted-work tags without rereading known labels."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

from .archive import LEVELS
from .civitai_gateway import bounded_int
from .profile_reacted_tags import Observation, ProfileReactionTags, ReactionEvidence
from .provider_tags import tag_names
from .social_gateway import MAX_PAGES, PAGE_SIZE, REACTIONS, SocialError, reaction_page

if TYPE_CHECKING:
    from .recommendations import Context


def _tags(data: object) -> frozenset[str] | None:
    try:
        labels = tag_names(data)
    except SocialError:
        return None
    return labels if labels is None or len(labels) <= 128 else None


def collect_reaction_tags(
    index: ProfileReactionTags,
    context: Context,
    ratings: int,
    generation: str,
    admitted: Callable[[], AbstractContextManager[None]],
) -> ReactionEvidence:
    with index.jobs.collecting():
        return _collect(index, context, ratings, generation, admitted)


def _collect(
    index: ProfileReactionTags,
    context: Context,
    ratings: int,
    generation: str,
    admitted: Callable[[], AbstractContextManager[None]],
) -> ReactionEvidence:
    owner = context.owner
    deadline = min(context.deadline - 24, time.monotonic() + 55)
    with admitted():
        state = index.begin(owner, ratings, generation)
        incremental = index.incremental(state)

    while not state.complete and state.pages < MAX_PAGES:
        query: dict[str, object] = {
            "limit": PAGE_SIZE,
            "period": "AllTime",
            "sort": "Newest",
            "reactions": REACTIONS,
            "browsingLevel": ratings,
        }
        if not incremental:
            query["include"] = ["tags"]
        if state.cursor is not None:
            query["cursor"] = state.cursor
        try:
            raw = context.gateway.taste_listing(
                query, owner, context.stop, deadline, context.allowed
            )
            rows, cursor = reaction_page(raw, owner)
            if not isinstance(raw, dict) or not isinstance(items := raw.get("items"), list):
                raise SocialError("provider-shape")
            batch = []
            for (artwork, _, _, reactions), item in zip(rows, items, strict=True):
                level = item.get("browsingLevel")
                if level is not None:
                    normalized = bounded_int(level)
                    if (
                        normalized is None
                        or normalized not in LEVELS.values()
                        or not normalized & ratings
                    ):
                        raise SocialError("profile-level")
                batch.append(Observation(artwork, reactions, _tags(item.get("tags"))))
            with admitted():
                state = index.append(state, batch, cursor)
        except SocialError as error:
            if str(error) in {"account-unavailable", "provider-busy"}:
                raise
            # A held or malformed page cannot advance the saved cursor.
            break

    with admitted():
        missing = index.missing(state, 48)
    for start in range(0, len(missing), 12):
        batch_ids = missing[start : start + 12]
        try:
            normalized_tags = context.gateway.trait_batch(
                "tag.getVotableTags", batch_ids, owner, context.stop, deadline, context.allowed
            )
        except SocialError as error:
            if str(error) == "account-unavailable":
                raise
            break
        observed = [
            Observation(ident, frozenset(), _tags(raw))
            for ident, raw in zip(batch_ids, normalized_tags, strict=True)
        ]
        with admitted():
            index.fill(state, observed)
    with admitted():
        return index.summary(state)
