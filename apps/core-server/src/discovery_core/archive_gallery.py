"""Read-only SDK gallery queries over a selected Chicago archive window."""

import json
import math
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Literal

from .archive import CHICAGO, LEVELS, Archive, Window, bind_archive_coverage
from .content_policy import Audience
from .gallery_counts import GalleryCounts, gallery_counts
from .gallery_models import matches_model, model_labels
from .media_availability import MissingArtwork
from .module_contracts import PersonalView
from .social_snapshots import PublishedSocial, SocialProjection, SocialSnapshot

Segment = Literal["all", "morning", "evening"]
GalleryNavigation = Literal["newer", "older"] | int
GalleryMediaType = Literal["all", "image", "video"]
PAGE_SIZE = 12
MAX_OFFSET = 12_000


def reaction_counts(raw: str) -> dict[str, int]:
    try:
        value = json.loads(raw)
    except ValueError, RecursionError, TypeError:
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        key: count
        for key in ("likeCount", "heartCount", "laughCount", "cryCount")
        if type(count := value.get(key)) is int and 0 <= count <= 2**31 - 1
    }


@dataclass(frozen=True)
class GalleryWindow:
    day: date | None
    segment: Segment
    model: str | tuple[str, ...] | None = None
    audience: Audience | None = field(default=None, compare=False, repr=False)
    policy_key: str = ""
    media_type: GalleryMediaType = "all"
    prefer_available: bool = field(default=False, compare=False, repr=False)
    volume_limit: int | None = None

    @property
    def selected_models(self) -> tuple[str, ...]:
        if isinstance(self.model, str):
            return (self.model,)
        return tuple(sorted(set(self.model or ())))

    def resolved(self, page: Mapping[str, object]) -> GalleryWindow:
        segment = page["segment"]
        if segment not in ("all", "morning", "evening"):
            raise ValueError("Invalid resolved gallery period.")
        return replace(
            self,
            day=date.fromisoformat(str(page["day"])),
            segment=segment,
            model=self.selected_models,
            prefer_available=False,
        )

    def bind_filters(self, db: sqlite3.Connection) -> None:
        audience, model = self.audience, self.selected_models

        def permitted(ident: int, author: int | None, name: str | None) -> bool:
            return audience is None or audience.allows(ident, author, name)

        db.create_function(
            "gallery_model", 1, lambda raw: matches_model(raw, model), deterministic=True
        )
        media = self.media_type
        db.create_function(
            "gallery_media",
            1,
            lambda kind: kind in ("image", "video") and (media == "all" or kind == media),
            deterministic=True,
        )
        db.create_function("gallery_permitted", 3, permitted, deterministic=True)


def visible_window(day: date, segment: Segment) -> tuple[int, int]:
    if segment != "all":
        window = Window.on(day, segment)
        return window.start_ms, window.end_ms
    return Window.on(day, "morning").start_ms, Window.on(day, "evening").end_ms


@dataclass(frozen=True)
class GalleryOrder:
    view: PersonalView
    signals: SocialProjection | None
    owner_name: str | None

    def tier(
        self,
        creator_id: int | None,
        key: str,
        prepared: Mapping[tuple[int | None, str], int] | None = None,
    ) -> int:
        signals = self.signals
        if signals is None:
            return 3
        if isinstance(signals, SocialSnapshot) and not (
            signals.followed or signals.reacted or signals.names
        ):
            return 3
        if isinstance(signals, PublishedSocial) and not (
            signals.followed or signals.receipt.reactions
        ):
            return 3
        if creator_id == signals.owner or (
            creator_id is None and self.owner_name is not None and key == self.owner_name.casefold()
        ):
            return 0
        if creator_id in signals.followed:
            return 1
        if isinstance(signals, PublishedSocial):
            values = prepared if prepared is not None else {}
            return 2 if (creator_id, key) in values else 3
        if creator_id in signals.reacted or (creator_id is None and key in signals.names):
            return 2
        return 3


@dataclass(frozen=True)
class Cover:
    key: str
    author: int | None
    artwork: int
    works: int
    quality: float
    creator: str
    media_type: str
    preview: bool
    reactions: int
    stats: dict[str, int] = field(default_factory=dict)
    position: int = 1

    def card(self, media: bool) -> dict[str, object]:
        return {
            "id": self.artwork,
            "creator": self.creator,
            "media_type": self.media_type,
            "hasMedia": media and self.preview,
            "reactions": self.reactions,
            "works": self.works,
            "stats": self.stats,
            "position": self.position,
        }


class ArchiveGallery:
    def __init__(self, archive: Archive):
        self.archive = archive

    def popular(
        self,
        window: GalleryWindow,
        ratings: Sequence[str],
        offset: int,
        media: bool,
        order: GalleryOrder | None = None,
        *,
        metadata_only: bool = False,
        retain_order: bool = False,
        viewed_creators: Callable[[date], frozenset[str]] | None = None,
    ) -> dict[str, object]:
        if not 0 <= offset <= MAX_OFFSET:
            raise ValueError("Gallery offset is out of range.")
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        placeholders = ",".join("?" for _ in levels)
        today = datetime.now(CHICAGO).date()
        earliest = date(2000, 1, 1)
        with self.archive.connection() as db:
            db.execute("BEGIN")
            bind_archive_coverage(db)
            day = window.day
            segment = window.segment
            if day is None and levels:
                # Prefer the newest finished day with at least one complete requested
                # period. A standalone half may open instead of an incomplete union.
                result = db.execute(
                    f"""SELECT day,
                        COUNT(*) FILTER (WHERE status='complete' AND archive_canonical(day,segment,start_ms,end_ms) AND segment='morning') AS morning,
                        COUNT(*) FILTER (WHERE status='complete' AND archive_canonical(day,segment,start_ms,end_ms) AND segment='evening') AS evening
                        FROM feeds WHERE day BETWEEN ? AND ? AND rating IN ({placeholders})
                        AND (?='all' OR segment=?) GROUP BY day
                        ORDER BY (morning=? OR evening=?) DESC, day DESC LIMIT 1""",  # noqa: S608
                    (
                        earliest.isoformat(),
                        (today - timedelta(days=1)).isoformat(),
                        *levels,
                        segment,
                        segment,
                        len(levels),
                        len(levels),
                    ),
                ).fetchone()
                if result is not None:
                    day = date.fromisoformat(result["day"])
                    if segment == "all":
                        morning, evening = (
                            result["morning"] == len(levels),
                            result["evening"] == len(levels),
                        )
                        if morning != evening:
                            segment = "morning" if morning else "evening"
            elif day is not None and window.prefer_available and earliest <= day < today and levels:
                known = {
                    period
                    for (period,) in db.execute(
                        f"""SELECT segment FROM feeds WHERE day=? AND rating IN ({placeholders})
                            AND status='complete' AND archive_canonical(day,segment,start_ms,end_ms) GROUP BY segment HAVING COUNT(*)=?""",  # noqa: S608
                        (day.isoformat(), *levels, len(levels)),
                    )
                }
                if known == {"morning", "evening"}:
                    segment = "all"
                elif "evening" in known:
                    segment = "evening"
                elif "morning" in known:
                    segment = "morning"
            segments = ("morning", "evening") if segment == "all" else (segment,)
            segment_holes = ",".join("?" for _ in segments)
            day = day or today - timedelta(days=1)
            if not earliest <= day <= today:
                raise ValueError("Gallery date is out of range.")
            response: dict[str, object] = {
                "day": day.isoformat(),
                "segment": segment,
                "mediaFilter": window.media_type,
                "model": window.selected_models[0] if len(window.selected_models) == 1 else None,
                "selectedModels": list(window.selected_models),
                "models": [],
                "offset": offset,
                "pageSize": PAGE_SIZE,
                "hasNext": False,
                "coverage": "missing",
                "cards": [],
                "counts": None,
            }
            if not levels:
                return response
            complete, known = db.execute(
                f"""SELECT COUNT(*) FILTER (WHERE status='complete' AND archive_canonical(day,segment,start_ms,end_ms)), COUNT(*)
                    FROM feeds WHERE day=? AND rating IN ({placeholders})
                    AND segment IN ({segment_holes})""",  # noqa: S608 - placeholders only
                (day.isoformat(), *levels, *segments),
            ).fetchone()
            if complete == len(segments) * len(levels):
                response["coverage"] = "complete"
            elif known:
                response["coverage"] = "partial"
            start, end = visible_window(day, segment)
            window.bind_filters(db)
            response["counts"] = gallery_counts(db, window, levels, start, end)
            raws = db.execute(
                f"""SELECT base_model, count(*) AS uses FROM metadata
                WHERE rating IN ({placeholders}) AND created_ms>=? AND created_ms<?
                AND availability='available' AND creator IS NOT NULL AND creator<>''
                AND gallery_media(media_type) AND base_model IS NOT NULL
                AND gallery_permitted(id,creator_id,creator)
                GROUP BY base_model ORDER BY uses DESC,base_model LIMIT 256""",  # noqa: S608
                (*levels, start, end),
            )
            model_counts: Counter[str] = Counter()
            for raw, uses in raws:
                for label in model_labels(raw):
                    model_counts[label] += uses
            response["models"] = sorted(
                sorted(model_counts, key=lambda label: (-model_counts[label], label))[:100],
                key=str.casefold,
            )
            if metadata_only or order is not None and order.signals is None:
                return response
            db.create_function("creator_key", 1, str.casefold, deterministic=True)
            encountered = viewed_creators(day) if viewed_creators else frozenset()
            db.create_function(
                "encountered_creator", 1, encountered.__contains__, deterministic=True
            )
            affinity = None
            if order is not None and isinstance(order.signals, PublishedSocial):
                targets = db.execute(
                    f"""SELECT DISTINCT creator_id,creator_key(creator) FROM metadata
                    WHERE rating IN ({placeholders}) AND created_ms>=? AND created_ms<?
                    AND availability='available' AND creator IS NOT NULL AND creator<>''
                    AND gallery_media(media_type) AND gallery_model(base_model)
                    AND gallery_permitted(id,creator_id,creator)""",  # noqa: S608 - placeholders only
                    (*levels, start, end),
                )
                affinity = order.signals.affinities(targets)
            db.create_function(
                "signal_tier",
                2,
                (lambda ident, name: order.tier(ident, name, affinity))
                if order
                else lambda _ident, _name: 3,
                deterministic=True,
            )
            rows = db.execute(
                f"""WITH visible AS (
                    SELECT id, creator, creator_id, media_type, thumbnail IS NOT NULL AS preview,
                    creator_key(creator) AS name_key, created_ms, max(0,reactions) AS reactions, stats
                    FROM metadata WHERE rating IN ({placeholders}) AND created_ms>=?
                    AND created_ms<? AND availability='available' AND creator IS NOT NULL
                    AND creator<>'' AND gallery_media(media_type) AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)
                ), representatives AS (
                    SELECT *, total(reactions) OVER creator_group AS score,
                    max(created_ms) OVER creator_group AS newest,
                    count(*) OVER creator_group AS works,
                    count(*) FILTER (WHERE media_type='image') OVER creator_group AS all_images,
                    count(*) FILTER (WHERE media_type='video') OVER creator_group AS all_videos,
                    row_number() OVER (PARTITION BY name_key ORDER BY created_ms DESC,id DESC) AS position,
                    first_value(creator) OVER (
                        PARTITION BY name_key ORDER BY created_ms DESC,id DESC
                    ) AS display_name,
                    first_value(creator_id) OVER (
                        PARTITION BY name_key
                        ORDER BY creator_id IS NULL,created_ms DESC,id DESC
                    ) AS author,
                    row_number() OVER (
                        PARTITION BY name_key ORDER BY reactions DESC,created_ms DESC,id DESC
                    ) AS cover_order
                    FROM visible WINDOW creator_group AS (PARTITION BY name_key)
                ) SELECT id,display_name,media_type,preview,score,works,stats,position,
                    count(*) OVER () AS artist_total,SUM(all_images) OVER () AS image_total,
                    SUM(all_videos) OVER () AS video_total
                    FROM representatives WHERE cover_order=1 AND (? IS NULL OR works<?)
                    AND signal_tier(author,name_key)>=?
                    ORDER BY encountered_creator(name_key),signal_tier(author,name_key),
                    score DESC,newest DESC,name_key
                    LIMIT ? OFFSET ?""",  # noqa: S608
                (
                    *levels,
                    start,
                    end,
                    window.volume_limit,
                    window.volume_limit,
                    3 if order and order.view == "new" else 0,
                    MAX_OFFSET + PAGE_SIZE if retain_order else PAGE_SIZE + 1,
                    0 if retain_order else offset,
                ),
            ).fetchall()
            counts = response["counts"]
            if isinstance(counts, dict):
                capped = rows[0] if rows else None
                if capped:
                    counts.update(
                        artists=capped["artist_total"],
                        images=capped["image_total"],
                        videos=capped["video_total"],
                    )
                elif offset == 0:
                    counts.update(artists=0, images=0, videos=0)
            all_cards = [
                {
                    "id": row["id"],
                    "creator": row["display_name"],
                    "media_type": row["media_type"],
                    "hasMedia": media and bool(row["preview"]),
                    "reactions": int(row["score"]),
                    "works": row["works"],
                    "stats": reaction_counts(row["stats"]),
                    "position": row["position"],
                }
                for row in rows
            ]
            if retain_order:
                response["archiveOrder"] = all_cards
                response["cards"] = all_cards[offset : offset + PAGE_SIZE]
                response["hasNext"] = (
                    len(rows) > offset + PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET
                )
            else:
                response["cards"] = all_cards[:PAGE_SIZE]
                response["hasNext"] = len(rows) > PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET
            return response

    def summary(
        self,
        window: GalleryWindow,
        ratings: Sequence[str],
        keys: frozenset[str],
    ) -> GalleryCounts | None:
        if window.day is None:
            return None
        with self.archive.connection() as db:
            window.bind_filters(db)
            return gallery_counts(
                db,
                window,
                tuple(dict.fromkeys(LEVELS[rating] for rating in ratings)),
                *visible_window(window.day, window.segment),
                selected_keys=keys,
            )

    def covers(self, window: GalleryWindow, ratings: Sequence[str]) -> list[Cover]:
        levels = tuple(dict.fromkeys(LEVELS[r] for r in ratings))
        day = window.day
        if not levels or day is None or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date():
            return []
        holes = ",".join("?" for _ in levels)
        with self.archive.connection() as db:
            window.bind_filters(db)
            db.create_function("creator_key", 1, str.casefold, deterministic=True)
            rows = db.execute(
                f"""WITH visible AS (
                    SELECT id, creator, creator_id, creator_key(creator) AS name_key, media_type,
                    thumbnail IS NOT NULL AS preview, created_ms, max(0,reactions) AS reactions, stats
                    FROM metadata WHERE rating IN ({holes}) AND created_ms>=? AND created_ms<?
                    AND availability='available' AND creator IS NOT NULL AND creator<>''
                    AND gallery_media(media_type) AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)
                ), ranked AS (
                    SELECT *, avg(reactions) over () AS prior,
                    row_number() OVER (PARTITION BY name_key ORDER BY created_ms DESC,id DESC) AS position,
                    first_value(creator_id) OVER (
                        PARTITION BY name_key ORDER BY creator_id IS NULL,created_ms DESC,id DESC
                    ) AS author,
                    first_value(creator) OVER (
                        PARTITION BY name_key ORDER BY created_ms DESC,id DESC
                    ) AS display_name,
                    row_number() OVER (
                        PARTITION BY name_key ORDER BY reactions DESC,created_ms DESC,id DESC
                    ) AS cover_order
                    FROM visible
                ), weighted AS (
                    SELECT *, case cover_order WHEN 1 THEN 1.0 WHEN 2 THEN 0.8 WHEN 3 THEN 0.6
                        WHEN 4 THEN 0.4 WHEN 5 THEN 0.2 ELSE 0.0 END AS weight FROM ranked
                ), summarized AS (
                    SELECT *, count(*) OVER authors AS works,
                    total(reactions) OVER authors AS total_reactions,
                    total(reactions * weight) OVER authors AS weighted_reactions,
                    total(weight) OVER authors AS weight_total
                    FROM weighted WINDOW authors AS (PARTITION BY name_key)
                ) SELECT * FROM summarized WHERE cover_order=1 AND (? IS NULL OR works<?)
                    ORDER BY total_reactions DESC,created_ms DESC,name_key
                    LIMIT ?""",  # noqa: S608 - placeholders only
                (
                    *levels,
                    *visible_window(day, window.segment),
                    window.volume_limit,
                    window.volume_limit,
                    MAX_OFFSET + PAGE_SIZE,
                ),
            ).fetchall()
        return [
            Cover(
                row["name_key"],
                row["author"],
                row["id"],
                row["works"],
                math.log1p(
                    (row["weighted_reactions"] + 2 * row["prior"]) / (row["weight_total"] + 2)
                ),
                row["display_name"],
                row["media_type"],
                bool(row["preview"]),
                int(row["total_reactions"]),
                reaction_counts(row["stats"]),
                row["position"],
            )
            for row in rows
        ]

    def unchecked_tags(
        self, window: GalleryWindow, ratings: Sequence[str], attempted: set[int] | None = None
    ) -> tuple[int, ...]:
        audience = window.audience
        if audience is None or not audience.needs_tag_evidence or window.day is None or not ratings:
            return ()
        levels = tuple(dict.fromkeys(LEVELS[r] for r in ratings))
        holes = ",".join("?" for _ in levels)
        with self.archive.connection() as db:
            window.bind_filters(db)
            db.create_function(
                "needs_check",
                3,
                lambda ident, owner, name: (
                    (attempted is None or ident not in attempted)
                    and audience.can_check(ident)
                    and audience.allows(ident, owner, name, skip_tags=True)
                ),
                deterministic=True,
            )
            return tuple(
                row[0]
                for row in db.execute(
                    f"""SELECT id FROM metadata WHERE rating IN ({holes}) AND created_ms>=?
                    AND created_ms<? AND availability='available' AND creator IS NOT NULL
                    AND creator<>'' AND gallery_media(media_type) AND gallery_model(base_model)
                    AND needs_check(id,creator_id,creator) ORDER BY created_ms DESC,id DESC
                    LIMIT 240""",  # noqa: S608 - placeholders only
                    (*levels, *visible_window(window.day, window.segment)),
                )
            )

    def cover_models(self, ids: tuple[int, ...]) -> dict[int, tuple[int, ...]]:
        if not ids:
            return {}
        if len(ids) > MAX_OFFSET + PAGE_SIZE:
            raise ValueError("Too many enriched covers.")
        result = {}
        with self.archive.connection() as db:
            for start in range(0, len(ids), 96):
                batch = ids[start : start + 96]
                holes = ",".join("?" for _ in batch)
                for row in db.execute(
                    f"SELECT id,model_versions FROM metadata WHERE id IN ({holes})",  # noqa: S608
                    batch,
                ):
                    try:
                        items = json.loads(row["model_versions"])
                    except ValueError, RecursionError:
                        continue
                    if isinstance(items, list):
                        result[row["id"]] = tuple(
                            value for value in items[:32] if type(value) is int and value > 0
                        )
        return result

    def visible_covers(
        self, window: GalleryWindow, ratings: Sequence[str], covers: Sequence[Cover]
    ) -> set[int]:
        shown = self.visible_artists(window, ratings, tuple(cover.artwork for cover in covers))
        return {cover.artwork for cover in covers if shown.get(cover.artwork) == cover.key}

    def visible_artists(
        self,
        window: GalleryWindow,
        ratings: Sequence[str],
        ids: Sequence[int],
    ) -> dict[int, str]:
        if window.day is None or not ratings or not ids:
            return {}
        if len(ids) > 100:
            raise ValueError("Too many requested representatives.")
        levels = tuple(dict.fromkeys(LEVELS[r] for r in ratings))
        ratings_sql = ",".join("?" for _ in levels)
        id_sql = ",".join("?" for _ in ids)
        with self.archive.connection() as db:
            window.bind_filters(db)
            return {
                int(row[0]): str(row[1]).casefold()
                for row in db.execute(
                    f"""SELECT id,creator FROM metadata WHERE id IN ({id_sql}) AND rating IN ({ratings_sql})
                    AND created_ms>=? AND created_ms<? AND availability='available'
                    AND creator IS NOT NULL AND creator<>'' AND gallery_media(media_type)
                    AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)""",  # noqa: S608
                    (*ids, *levels, *visible_window(window.day, window.segment)),
                )
            }

    def artwork(
        self,
        window: GalleryWindow,
        ratings: Sequence[str],
        artwork: int | None,
        media: bool,
        navigation: GalleryNavigation | None = None,
        missing: frozenset[MissingArtwork] = frozenset(),
        *,
        creator: str | None = None,
    ) -> dict[str, object] | None:
        day = window.day
        if (
            day is None
            or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date()
            or (artwork is None) == (creator is None)
            or (creator is not None and (not isinstance(navigation, int) or navigation < 1))
        ):
            return None
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        if not levels:
            return None
        placeholders = ",".join("?" for _ in levels)
        start, end = visible_window(day, window.segment)
        params = (*levels, start, end)
        allowed = f"""rating IN ({placeholders}) AND created_ms>=? AND created_ms<?
            AND availability='available' AND creator IS NOT NULL AND creator<>''
            AND gallery_media(media_type) AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)"""
        viable = f"{allowed} AND gallery_playable(id,thumbnail,media_type)"
        with self.archive.connection() as db:
            db.execute("BEGIN")
            window.bind_filters(db)
            db.create_function("creator_key", 1, str.casefold, deterministic=True)
            db.create_function(
                "gallery_playable",
                3,
                lambda ident, url, kind: (ident, url, kind) not in missing,
                deterministic=True,
            )
            if creator is not None:
                assert isinstance(navigation, int)
                # A policy reprojection has no old artwork anchor. Select a new eligible
                # work inside the same creator window before returning any details.
                scope = f"{viable} AND creator_key(creator)=?"
                values = (*params, creator.casefold())
                candidate = db.execute(
                    f"""SELECT id FROM metadata WHERE {scope}
                    ORDER BY created_ms DESC,id DESC LIMIT 1 OFFSET ?""",  # noqa: S608
                    (*values, navigation - 1),
                ).fetchone()
                if candidate is None:
                    candidate = db.execute(
                        f"""SELECT id FROM metadata WHERE {scope}
                        ORDER BY created_ms ASC,id ASC LIMIT 1""",  # noqa: S608
                        values,
                    ).fetchone()
                if candidate is None:
                    return {"exhausted": True}
                artwork = candidate["id"]
                navigation = None
            assert artwork is not None
            row = db.execute(
                f"""SELECT id, created_ms, creator, media_type, stats, thumbnail,
                    thumbnail IS NOT NULL AS preview
                    FROM metadata WHERE id=? AND {allowed}""",  # noqa: S608
                (artwork, *params),
            ).fetchone()
            if row is None:
                return None
            creator_key = row["creator"].casefold()
            anchor_missing = (artwork, row["thumbnail"], row["media_type"]) in missing
            if navigation is not None:
                # The anchor must itself be allowed. A navigation target can only
                # come from that same creator and the currently allowed window.
                columns = (
                    "id, created_ms, creator, media_type, stats, thumbnail IS NOT NULL AS preview"
                )
                scope = f"{viable} AND creator_key(creator)=?"
                values = (*params, creator_key)
                if isinstance(navigation, int):
                    if navigation < 1:
                        return None
                    row = db.execute(
                        f"""SELECT {columns} FROM metadata WHERE {scope}
                        ORDER BY created_ms DESC,id DESC LIMIT 1 OFFSET ?""",  # noqa: S608
                        (*values, navigation - 1),
                    ).fetchone()
                else:
                    comparison, order = (">", "ASC") if navigation == "newer" else ("<", "DESC")
                    row = db.execute(
                        f"""SELECT {columns} FROM metadata WHERE {scope}
                        AND (created_ms,id) {comparison} (?,?)
                        ORDER BY created_ms {order},id {order} LIMIT 1""",  # noqa: S608
                        (*values, row["created_ms"], artwork),
                    ).fetchone()
                    if row is None:
                        row = db.execute(
                            f"""SELECT {columns} FROM metadata WHERE {scope}
                            ORDER BY created_ms {order},id {order} LIMIT 1""",  # noqa: S608
                            values,
                        ).fetchone()
                if row is None:
                    if anchor_missing and isinstance(navigation, str):
                        return {"exhausted": True}
                    return None
                artwork = row["id"]
            elif anchor_missing:
                return None
            neighbors = []
            for comparison, order in ((">", "ASC"), ("<", "DESC")):
                neighbor = db.execute(
                    f"""SELECT id FROM metadata WHERE {viable} AND creator_key(creator)=?
                        AND (created_ms,id) {comparison} (?,?)
                        ORDER BY created_ms {order},id {order} LIMIT 1""",  # noqa: S608
                    (*params, creator_key, row["created_ms"], artwork),
                ).fetchone()
                neighbors.append(neighbor["id"] if neighbor is not None else None)
            position, works, reactions = db.execute(
                f"""SELECT 1+count(*) FILTER (WHERE (created_ms,id)>(?,?)),
                    count(*),coalesce(sum(max(0,reactions)),0)
                    FROM metadata WHERE {viable} AND creator_key(creator)=?""",  # noqa: S608
                (row["created_ms"], artwork, *params, creator_key),
            ).fetchone()
        return {
            "id": artwork,
            "creator": row["creator"],
            "media_type": row["media_type"],
            "hasMedia": media and bool(row["preview"]),
            "newer": neighbors[0],
            "older": neighbors[1],
            "stats": reaction_counts(row["stats"]),
            "position": position,
            "works": works,
            "reactions": reactions,
        }

    def visible_artworks(
        self,
        window: GalleryWindow,
        ratings: Sequence[str],
        artworks: Sequence[int],
    ) -> tuple[tuple[int, str], ...]:
        return tuple(
            (ident, creator)
            for ident, creator, _ in self.visible_card_targets(window, ratings, artworks)
        )

    def visible_card_targets(
        self, window: GalleryWindow, ratings: Sequence[str], artworks: Sequence[int]
    ) -> tuple[tuple[int, str, int | None], ...]:
        day = window.day
        if (
            day is None
            or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date()
            or not artworks
            or not ratings
        ):
            return ()
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        holes = ",".join("?" for _ in levels)
        ids = ",".join("?" for _ in artworks)
        with self.archive.connection() as db:
            window.bind_filters(db)
            return tuple(
                (row[0], row[1], row[2])
                for row in db.execute(
                    f"""SELECT id,creator,creator_id FROM metadata WHERE id IN ({ids})
                    AND rating IN ({holes}) AND created_ms>=? AND created_ms<? AND availability='available'
                    AND creator IS NOT NULL AND creator<>'' AND gallery_media(media_type)
                    AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)""",  # noqa: S608
                    (*artworks, *levels, *visible_window(day, window.segment)),
                )
            )

    def action_target(
        self, window: GalleryWindow, ratings: Sequence[str], artwork: int
    ) -> tuple[int, int | None] | None:
        day = window.day
        if (
            day is None
            or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date()
            or not ratings
        ):
            return None
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        holes = ",".join("?" for _ in levels)
        with self.archive.connection() as db:
            window.bind_filters(db)
            row = db.execute(
                f"""SELECT id,creator_id FROM metadata WHERE id=?
                    AND created_ms>=? AND created_ms<? AND rating IN ({holes})
                    AND availability='available' AND creator IS NOT NULL AND creator<>''
                    AND gallery_media(media_type) AND gallery_model(base_model)
                    AND gallery_permitted(id,creator_id,creator)""",  # noqa: S608
                (artwork, *visible_window(day, window.segment), *levels),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def media(
        self, window: GalleryWindow, ratings: Sequence[str], artwork: int
    ) -> tuple[str, str] | None:
        day = window.day
        if day is None or not date(2000, 1, 1) <= day <= datetime.now(CHICAGO).date():
            return None
        levels = tuple(dict.fromkeys(LEVELS[rating] for rating in ratings))
        if not levels:
            return None
        placeholders = ",".join("?" for _ in levels)
        with self.archive.connection() as db:
            window.bind_filters(db)
            row = db.execute(
                f"""SELECT thumbnail,media_type FROM metadata WHERE id=?
                    AND created_ms>=? AND created_ms<? AND rating IN ({placeholders})
                    AND availability='available' AND thumbnail IS NOT NULL
                    AND creator IS NOT NULL AND creator<>'' AND gallery_media(media_type)
                    AND gallery_model(base_model) AND gallery_permitted(id,creator_id,creator)""",  # noqa: S608
                (artwork, *visible_window(day, window.segment), *levels),
            ).fetchone()
        if row is None:
            return None
        return str(row["thumbnail"]), str(row["media_type"])
