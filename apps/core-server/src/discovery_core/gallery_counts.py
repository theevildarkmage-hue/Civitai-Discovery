"""Aggregate the current gallery scope without exposing excluded rows."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import TYPE_CHECKING, TypedDict

from .content_policy import Audience

if TYPE_CHECKING:
    from .archive_gallery import GalleryWindow


class GalleryCounts(TypedDict):
    artists: int
    images: int
    videos: int
    accountHidden: int
    pendingPolicy: int
    preferenceHidden: int


def _state(audience: Audience | None, ident: int, creator: int | None, name: str) -> int:
    if audience is None or audience.allows(ident, creator, name):
        return 1
    if (
        audience.needs_tag_evidence
        and audience.known(ident) is None
        and audience.allows(ident, creator, name, skip_tags=True)
    ):
        return 0
    return -1


def gallery_counts(
    db: sqlite3.Connection,
    window: GalleryWindow,
    levels: Sequence[int],
    begin: int,
    end: int,
    selected_keys: frozenset[str] | None = None,
) -> GalleryCounts | None:
    audience = window.audience
    if audience is not None and audience.required and audience.rules is None:
        # Do not derive a side channel about records for an unproved policy context.
        return None
    if not levels:
        return {
            "artists": 0,
            "images": 0,
            "videos": 0,
            "accountHidden": 0,
            "pendingPolicy": 0,
            "preferenceHidden": 0,
        }
    db.create_function("count_creator", 1, str.casefold, deterministic=True)
    db.create_function(
        "count_policy",
        3,
        lambda ident, creator, name: _state(audience, ident, creator, name),
        deterministic=True,
    )
    db.create_function(
        "in_view", 1, lambda key: selected_keys is None or key in selected_keys, deterministic=True
    )
    holes = ",".join("?" for _ in levels)
    # Work volume includes both media types, matching the legacy selected archive.
    limit = window.volume_limit
    row = db.execute(
        f"""WITH eligible AS (
            SELECT count_creator(creator) AS key, media_type,
                count_policy(id,creator_id,creator) AS allowed
            FROM metadata WHERE rating IN ({holes}) AND created_ms>=? AND created_ms<?
            AND availability='available' AND creator IS NOT NULL AND creator<>''
            AND gallery_media(media_type) AND gallery_model(base_model)
        ), grouped AS (
            SELECT key, SUM(allowed=1 AND media_type='image') AS images,
                SUM(allowed=1 AND media_type='video') AS videos,
                SUM(allowed=0) AS uncertain
            FROM eligible GROUP BY key
        ), projected AS (
            SELECT *, (? IS NOT NULL AND images+videos>=?) AS over_limit FROM grouped
        ) SELECT count(*) FILTER (WHERE images+videos>0 AND in_view(key) AND NOT over_limit),
                 COALESCE(SUM(images) FILTER(WHERE in_view(key) AND NOT over_limit),0),
                 COALESCE(SUM(videos) FILTER(WHERE in_view(key) AND NOT over_limit),0),
                 count(*) FILTER (WHERE images+videos=0 AND uncertain=0),
                 count(*) FILTER (WHERE images+videos=0 AND uncertain>0),
                 count(*) FILTER (WHERE over_limit)
          FROM projected""",  # noqa: S608 - numeric placeholders only
        (*levels, begin, end, limit, limit),
    ).fetchone()
    return {
        "artists": int(row[0]),
        "images": int(row[1]),
        "videos": int(row[2]),
        "accountHidden": int(row[3]),
        "pendingPolicy": int(row[4]),
        "preferenceHidden": int(row[5]),
    }
