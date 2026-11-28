"""Broker for verified Community access, sanitized feed pages and explicit writes."""

import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .archive import LEVELS
from .civitai_gateway import bounded_int, bounded_text
from .community_wire import CommunityArt, CommunityError, EdgeOperation
from .content_policy import Audience
from .gallery_models import model_labels
from .media_availability import MissingArtwork

PAGE = 8
FIRST_PAINT_ROWS = 4
PRESENTATION_PAGES = 6
PRESENTATION_CAP = PAGE * PRESENTATION_PAGES
PRESENTATION_TTL = 180
NOTICE_PAGES = 4
NOTICE_TIMEOUT = 12
INTENT_TTL = 120
CURSOR = re.compile(r"[1-9][0-9]{0,15}")
Intent = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{32}$")]
ArtworkId = Annotated[int, Field(gt=0, le=2**53 - 1)]
Reason = Literal["inappropriate", "abuse", "ownership", "unavailable"]
NoticeMedia = Literal["all", "image", "video"]


class CommunityCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    action: Literal["verify", "recommend", "report"]
    artwork: ArtworkId | None = None
    intent: Intent | None = None
    reason: Reason | None = None

    @model_validator(mode="after")
    def parameters(self) -> CommunityCommand:
        valid = (
            self.artwork is not None and self.intent is None and self.reason is None
            if self.action == "verify"
            else self.artwork is None and self.intent is not None and self.reason is None
            if self.action == "recommend"
            else self.artwork is not None and self.intent is None and self.reason is not None
        )
        if not valid:
            raise ValueError("Community operation fields do not match.")
        return self


class CommunityBackend(Protocol):
    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]: ...


class ArtworkBackend(Protocol):
    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None: ...


@dataclass(frozen=True)
class CommunityScope:
    app: str
    owner: int
    approval: str
    policy: str
    ratings: frozenset[int]
    media: bool
    writes: bool
    audience: Audience | None = field(compare=False, repr=False)


@dataclass(frozen=True)
class Presentation:
    scope: CommunityScope
    expires: float
    cards: dict[int, CommunityArt]
    next_cursor: str | None
    requested_pages: int
    dates: dict[int, datetime]
    credits: dict[int, str]
    resume_key: str
    unprepared: "tuple[FeedRow, ...]" = ()


@dataclass(frozen=True)
class FeedRow:
    ident: int
    creator: int
    recommender: str
    stamp: datetime


@dataclass(frozen=True)
class Pending:
    scope: CommunityScope
    expires: float
    artwork: CommunityArt
    key: str
    display: bool


def _timestamp(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not 0 < len(raw) <= 64:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed.astimezone(UTC) if parsed.tzinfo else None
    except ValueError, OverflowError:
        return None


def _quota(raw: object) -> dict[str, object]:
    if (
        not isinstance(raw, dict)
        or type(used := raw.get("used")) is not int
        or not 0 <= used <= 1_000_000
        or "limit" not in raw
        or (reset := _timestamp(raw.get("resetsAt"))) is None
    ):
        raise CommunityError("unavailable")
    limit = raw["limit"]
    if raw.get("unlimited") is True:
        if limit is not None or raw.get("remaining") is not None:
            raise CommunityError("unavailable")
    elif type(limit) is not int or not 0 <= used <= limit <= 10_000:
        raise CommunityError("unavailable")
    return {"used": used, "limit": limit, "resetsAt": reset.isoformat()}


def _permitted(scope: CommunityScope, art: CommunityArt, *, display: bool) -> bool:
    if art.rating not in LEVELS.values() or display and art.rating not in scope.ratings:
        return False
    audience = scope.audience
    if audience is None:
        return True
    if art.tags is not None:
        audience = replace(
            audience,
            evidence={**audience.evidence, art.id: replace(art.tags, observed=audience.now)},
        )
    return audience.allows(art.id, art.creator, art.username)


def _labels(artwork: CommunityArt) -> tuple[str, ...]:
    return model_labels(artwork.base_model) or ("Unknown",)


def _matches_filters(artwork: CommunityArt, media: str, models: tuple[str, ...]) -> bool:
    return (media == "all" or artwork.media == media) and (
        not models or not set(models).isdisjoint(_labels(artwork))
    )


class Community:
    def __init__(self, backend: CommunityBackend, artwork: ArtworkBackend):
        self.backend = backend
        self.artwork = artwork
        self.operations = threading.Lock()
        self.preparation = threading.Lock()
        self.notices = threading.Lock()
        self.lock = threading.Lock()
        self.pages: dict[str, Presentation] = {}
        self.intents: dict[str, Pending] = {}

    def _status(self, owner: int) -> tuple[dict[str, object], bool, bool]:
        value = self.backend.request(owner, "status", {})
        member = value.get("member")
        if not isinstance(member, dict) or bounded_int(member.get("id")) != owner:
            raise CommunityError("reconnect")
        policy = value.get("beta")
        if not isinstance(policy, dict) or policy.get("available") is not True:
            raise CommunityError("unavailable")
        if policy.get("accessMode") != "public" or value.get("development") is not False:
            raise CommunityError("denied")
        return (
            _quota(value.get("quota")),
            policy.get("submissions") is True,
            policy.get("reporting") is True,
        )

    def _card(self, art: CommunityArt) -> dict[str, object]:
        return {
            "artwork": art.id,
            "creator": art.username,
            "creatorId": art.creator,
            "media": art.media,
            "createdDay": art.created_day,
            "models": _labels(art),
        }

    def _lookup(
        self,
        scope: CommunityScope,
        ident: int,
        allowed: Callable[[], bool],
        deadline: float,
    ) -> CommunityArt | None:
        audience = scope.audience
        if audience and ident in audience.exclusions:
            return None
        art = self.artwork.lookup(
            ident,
            scope.owner,
            allowed,
            deadline,
            tags=bool(audience and audience.needs_tag_evidence and audience.known(ident) is None),
        )
        return art if art is not None and art.id == ident else None

    def _feed(
        self, owner: int, cursor: str | None, *, notice: bool = False
    ) -> tuple[list[FeedRow], str | None]:
        raw = self.backend.request(owner, "gallery", {"cursor": cursor, "limit": PAGE})
        items, next_cursor = raw.get("items"), raw.get("nextCursor")
        cache = raw.get("cache")
        if (
            raw.get("feedVersion") != 3
            or not isinstance(items, list)
            or len(items) > PAGE
            or "nextCursor" not in raw
            or notice
            and isinstance(cache, dict)
            and cache.get("state") == "stale"
            or next_cursor is not None
            and (
                not isinstance(next_cursor, str)
                or CURSOR.fullmatch(next_cursor) is None
                or cursor is not None
                and int(next_cursor) >= int(cursor)
            )
        ):
            raise CommunityError("unavailable")
        seen: set[int] = set()
        rows: list[FeedRow] = []
        for row in items:
            if (
                not isinstance(row, dict)
                or (ident := bounded_int(row.get("imageId"))) is None
                or ident in seen
                or (creator := bounded_int(row.get("creatorId"))) is None
                or (recommender := bounded_text(row.get("recommender"), 200)) is None
                or (stamp := _timestamp(row.get("submittedAt"))) is None
            ):
                raise CommunityError("unavailable")
            seen.add(ident)
            rows.append(FeedRow(ident, creator, recommender, stamp))
        return rows, next_cursor

    def _eligible(
        self,
        scope: CommunityScope,
        row: FeedRow,
        allowed: Callable[[], bool],
        deadline: float,
    ) -> CommunityArt | None:
        if scope.audience and not scope.audience.allows(
            row.ident, row.creator, None, skip_tags=True
        ):
            return None
        artwork = self._lookup(scope, row.ident, allowed, deadline)
        if (
            artwork is not None
            and artwork.creator == row.creator
            and _permitted(scope, artwork, display=True)
        ):
            return artwork
        return None

    def page(
        self,
        scope: CommunityScope,
        cursor: str | None,
        allowed: Callable[[], bool],
        *,
        append: bool = False,
        progressive: bool = False,
    ) -> dict[str, object]:
        if not self.operations.acquire(blocking=False):
            raise CommunityError("busy")
        try:
            previous = None
            if cursor is not None:
                with self.lock:
                    previous = self.pages.get(scope.app)
                if (
                    previous is None
                    or previous.scope != scope
                    or previous.next_cursor != cursor
                    or previous.unprepared
                    or previous.expires < time.monotonic()
                ):
                    raise CommunityError("expired")
            if append and (previous is None or previous.requested_pages >= PRESENTATION_PAGES):
                raise CommunityError("expired")
            if not allowed():
                raise CommunityError("expired")
            quota, submit, report = self._status(scope.owner)
            items, next_cursor = self._feed(scope.owner, cursor)
            deadline = time.monotonic() + 15
            retained = previous if append else None
            cards = (
                {
                    ident: art
                    for ident, art in retained.cards.items()
                    if _permitted(scope, art, display=True)
                }
                if retained is not None
                else {}
            )
            dates = {
                ident: stamp
                for ident, stamp in (retained.dates.items() if retained else ())
                if ident in cards
            }
            credits = {
                ident: credit
                for ident, credit in (retained.credits.items() if retained else ())
                if ident in cards
            }
            requested = 1 if retained is None else retained.requested_pages + 1
            cut = FIRST_PAINT_ROWS if progressive and cursor is None and not append else len(items)
            pending = tuple(items[cut:])
            visible = self._prepare_rows(
                scope, items[:cut], allowed, deadline, cards, dates, credits
            )
            if not allowed():
                raise CommunityError("expired")
            key = secrets.token_urlsafe(24)
            with self.lock:
                self.pages[scope.app] = Presentation(
                    scope,
                    time.monotonic() + PRESENTATION_TTL,
                    cards,
                    next_cursor,
                    requested,
                    dates,
                    credits,
                    key,
                    pending,
                )
            return {
                "state": "ready",
                "items": visible,
                "more": next_cursor,
                "canAppend": bool(not pending and next_cursor and requested < PRESENTATION_PAGES),
                "quota": quota,
                "submissions": scope.writes and submit,
                "reporting": scope.writes and report,
                "resumeKey": key,
                "requestedPages": requested,
                "canPrepare": bool(pending),
            }
        finally:
            self.operations.release()

    def _prepare_rows(
        self,
        scope: CommunityScope,
        rows: list[FeedRow] | tuple[FeedRow, ...],
        allowed: Callable[[], bool],
        deadline: float,
        cards: dict[int, CommunityArt],
        dates: dict[int, datetime],
        credits: dict[int, str],
    ) -> list[dict[str, object]]:
        visible = []
        for row in rows:
            if row.ident in cards:
                # A repeated record cannot replace prior attribution or scope.
                continue
            if not allowed() or time.monotonic() >= deadline:
                raise CommunityError("expired")
            art = self._eligible(scope, row, allowed, deadline)
            if art is not None:
                cards[row.ident] = art
                dates[row.ident] = row.stamp
                credits[row.ident] = row.recommender
                visible.append(
                    {
                        **self._card(art),
                        "recommender": row.recommender,
                        "submittedAt": row.stamp.isoformat(),
                    }
                )
        return visible

    def prepare(
        self, scope: CommunityScope, key: str, allowed: Callable[[], bool]
    ) -> dict[str, object]:
        if not self.preparation.acquire(blocking=False):
            raise CommunityError("busy")
        try:
            with self.lock:
                page = self.pages.get(scope.app)
            if page is None or page.scope != scope or page.resume_key != key or not page.unprepared:
                raise CommunityError("expired")

            def current() -> bool:
                if time.monotonic() >= page.expires or not allowed():
                    return False
                with self.lock:
                    return self.pages.get(scope.app) is page

            if not current():
                raise CommunityError("expired")
            _, submit, report = self._status(scope.owner)
            if not current():
                raise CommunityError("expired")
            cards, dates, credits = dict(page.cards), dict(page.dates), dict(page.credits)
            items = self._prepare_rows(
                scope,
                page.unprepared,
                current,
                min(page.expires, time.monotonic() + 15),
                cards,
                dates,
                credits,
            )
            if not current():
                raise CommunityError("expired")
            with self.lock:
                if self.pages.get(scope.app) is not page or time.monotonic() >= page.expires:
                    raise CommunityError("expired")
                self.pages[scope.app] = replace(
                    page, cards=cards, dates=dates, credits=credits, unprepared=()
                )
            return {
                "state": "ready",
                "items": items,
                "submissions": scope.writes and submit,
                "reporting": scope.writes and report,
                "canAppend": bool(page.next_cursor and page.requested_pages < PRESENTATION_PAGES),
            }
        finally:
            self.preparation.release()

    def resume(
        self, scope: CommunityScope, key: str, allowed: Callable[[], bool]
    ) -> dict[str, object]:
        with self.lock:
            existing = self.pages.get(scope.app)
        if (
            existing is None
            or existing.scope != scope
            or existing.resume_key != key
            or existing.expires <= time.monotonic()
            or not allowed()
        ):
            raise CommunityError("expired")
        quota, submit, report = self._status(scope.owner)
        if not allowed():
            raise CommunityError("expired")
        with self.lock:
            if self.pages.get(scope.app) is not existing or existing.expires <= time.monotonic():
                raise CommunityError("expired")
            items = [
                {
                    **self._card(art),
                    "recommender": existing.credits[ident],
                    "submittedAt": existing.dates[ident].isoformat(),
                }
                for ident, art in existing.cards.items()
                if _permitted(scope, art, display=True)
            ]
        return {
            "state": "ready",
            "items": items,
            "more": existing.next_cursor,
            "canAppend": bool(
                not existing.unprepared
                and existing.next_cursor
                and existing.requested_pages < PRESENTATION_PAGES
            ),
            "quota": quota,
            "submissions": scope.writes and submit,
            "reporting": scope.writes and report,
            "resumeKey": existing.resume_key,
            "requestedPages": existing.requested_pages,
            "canPrepare": bool(existing.unprepared),
        }

    def notice(
        self,
        scope: CommunityScope,
        media: NoticeMedia,
        allowed: Callable[[], bool],
        *,
        models: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Compare the current authorized feed against what the owner already read."""
        if not self.notices.acquire(blocking=False):
            raise CommunityError("busy")
        try:
            with self.lock:
                baseline = self.pages.get(scope.app)
            if baseline is None or baseline.scope != scope or not allowed():
                raise CommunityError("expired")
            deadline = time.monotonic() + NOTICE_TIMEOUT
            self._status(scope.owner)
            newest = max(baseline.dates.values(), default=None)
            oldest = min(baseline.dates.values(), default=None) if baseline.next_cursor else None
            found: set[int] = set()
            known: set[int] = set(baseline.cards)
            restored = False
            cursor: str | None = None
            capped = False
            for _ in range(NOTICE_PAGES):
                if not allowed():
                    raise CommunityError("expired")
                if time.monotonic() >= deadline:
                    raise CommunityError("unavailable")
                rows, cursor = self._feed(scope.owner, cursor, notice=True)
                if cursor is not None and not rows:
                    raise CommunityError("unavailable")
                ended = False
                for row in rows:
                    if oldest is not None and row.stamp < oldest:
                        ended = True
                        break
                    if row.ident in known:
                        continue
                    if time.monotonic() >= deadline:
                        raise CommunityError("unavailable")
                    known.add(row.ident)
                    artwork = self._eligible(scope, row, allowed, deadline)
                    if artwork is not None and _matches_filters(artwork, media, models):
                        found.add(row.ident)
                        restored |= newest is not None and row.stamp <= newest
                capped = bool(cursor) and not ended
                if not capped:
                    break
            if not allowed():
                raise CommunityError("expired")
            if time.monotonic() >= deadline:
                raise CommunityError("unavailable")
            with self.lock:
                # The probe does not publish a presentation, extend media/write
                # admission, or consume the foreground paging cursor.
                if self.pages.get(scope.app) is not baseline:
                    raise CommunityError("expired")
            return {"state": "ready", "count": len(found), "capped": capped, "restored": restored}
        finally:
            self.notices.release()

    def command(
        self,
        scope: CommunityScope,
        command: CommunityCommand,
        allowed: Callable[[], bool],
    ) -> dict[str, object]:
        if not scope.writes:
            raise CommunityError("denied")
        if not self.operations.acquire(blocking=False):
            raise CommunityError("busy")
        try:
            if not allowed():
                raise CommunityError("expired")
            _, submit, report = self._status(scope.owner)
            if command.action == "report":
                assert command.artwork is not None
                if not report:
                    raise CommunityError("read-only")
                if self._presented(scope, command.artwork) is None or not allowed():
                    raise CommunityError("expired")
                response = self.backend.request(
                    scope.owner, "report", {"artwork": command.artwork, "reason": command.reason}
                )
                if response.get("reported") is not True:
                    raise CommunityError("unavailable")
                return {
                    "state": "reported",
                    **({"alreadyRecorded": True} if response.get("duplicate") is True else {}),
                }
            if not submit:
                raise CommunityError("read-only")
            deadline = time.monotonic() + 15
            if command.action == "verify":
                assert command.artwork is not None
                art = self._lookup(scope, command.artwork, allowed, deadline)
                if art is None or not _permitted(scope, art, display=False):
                    raise CommunityError("artwork-unavailable")
                if not allowed():
                    raise CommunityError("expired")
                response = self.backend.request(scope.owner, "verify", {"artwork": art.id})
                if bounded_int(response.get("imageId")) != art.id:
                    raise CommunityError("unavailable")
                intent = secrets.token_urlsafe(24)
                display = _permitted(scope, art, display=True)
                with self.lock:
                    for old in [
                        key for key, value in self.intents.items() if value.scope.app == scope.app
                    ]:
                        self.intents.pop(old)
                    self.intents[intent] = Pending(
                        scope,
                        time.monotonic() + INTENT_TTL,
                        art,
                        secrets.token_urlsafe(24),
                        display,
                    )
                return {
                    "state": "review",
                    "intent": intent,
                    "previewHidden": not display,
                    "item": self._card(art) if display else {"artwork": art.id, "media": art.media},
                    **(
                        {
                            "reviewRating": next(
                                label for label, level in LEVELS.items() if level == art.rating
                            )
                        }
                        if display
                        else {}
                    ),
                }
            assert command.intent is not None
            with self.lock:
                pending = self.intents.get(command.intent)
            if pending is None or pending.scope != scope or pending.expires < time.monotonic():
                raise CommunityError("expired")
            current = self._lookup(scope, pending.artwork.id, allowed, deadline)
            if (
                current is None
                or current != pending.artwork
                or not _permitted(scope, current, display=False)
                or time.monotonic() >= pending.expires
                or not allowed()
            ):
                with self.lock:
                    self.intents.pop(command.intent, None)
                raise CommunityError("expired")
            try:
                response = self.backend.request(
                    scope.owner,
                    "recommend",
                    {"artwork": current.id, "idempotencyKey": pending.key},
                )
                if bounded_int(response.get("imageId")) != current.id:
                    raise CommunityError("unavailable")
                quota = _quota(response.get("quota"))
            except CommunityError as error:
                if error.code in {"unavailable", "busy"}:
                    # Do not retry here. If the reader explicitly tries the
                    # same review again, retain its original idempotency key.
                    raise CommunityError("recommendation-unconfirmed") from None
                with self.lock:
                    self.intents.pop(command.intent, None)
                raise
            with self.lock:
                self.intents.pop(command.intent, None)
            return {"state": "submitted", "quota": quota}
        finally:
            self.operations.release()

    def _presented(self, scope: CommunityScope, artwork: int) -> CommunityArt | None:
        page = self._presentation(scope)
        if page is None:
            return None
        art = page.cards.get(artwork)
        return art if art and _permitted(scope, art, display=True) else None

    def _presentation(self, scope: CommunityScope) -> Presentation | None:
        with self.lock:
            page = self.pages.get(scope.app)
        if page is None or page.scope != scope or page.expires < time.monotonic():
            return None
        return page

    def select_artwork(
        self,
        scope: CommunityScope,
        artwork: int | None,
        creator: int | None,
        destination: Literal["newer", "older"] | int,
        media_filter: str,
        missing: frozenset[MissingArtwork] = frozenset(),
        *,
        models: tuple[str, ...] = (),
    ) -> dict[str, object]:
        page = self._presentation(scope)
        if page is None or (artwork is None) == (creator is None):
            raise CommunityError("expired")

        def permitted(item: CommunityArt) -> bool:
            return _matches_filters(item, media_filter, models) and _permitted(
                scope, item, display=True
            )

        if artwork is not None:
            anchor = page.cards.get(artwork)
            if anchor is None or not permitted(anchor):
                raise CommunityError("expired")
            creator = anchor.creator
        eligible = [
            item for item in page.cards.values() if item.creator == creator and permitted(item)
        ]
        group = [item for item in eligible if (item.id, item.source, item.media) not in missing]
        if not group:
            return {"exhausted": True}
        if isinstance(destination, int):
            if destination < 1 or (artwork is not None and destination > len(group)):
                raise CommunityError("expired")
            index = min(destination - 1, len(group) - 1)
        elif artwork is not None:
            offset = next(index for index, item in enumerate(eligible) if item.id == artwork)
            direction = 1 if destination == "older" else -1
            positions = {item.id: index for index, item in enumerate(group)}
            candidates = (
                eligible[(offset + step * direction) % len(eligible)].id
                for step in range(1, len(eligible) + 1)
            )
            index = next(positions[ident] for ident in candidates if ident in positions)
        else:
            raise CommunityError("expired")
        selected = group[index]
        return {
            "id": selected.id,
            "creator": selected.username,
            "createdDay": selected.created_day,
            "media_type": selected.media,
            "hasMedia": scope.media,
            "position": index + 1,
            "works": len(group),
        }

    def card_action_target(self, scope: CommunityScope, artwork: int) -> CommunityArt:
        art = self._presented(scope, artwork)
        if art is None:
            raise CommunityError("expired")
        return art

    def media(self, scope: CommunityScope, artwork: int, intent: str | None) -> tuple[str, str]:
        if not scope.media:
            raise CommunityError("expired")
        if intent is None:
            art = self._presented(scope, artwork)
        else:
            with self.lock:
                pending = self.intents.get(intent)
            art = (
                pending.artwork
                if pending
                and pending.scope == scope
                and pending.display
                and pending.expires >= time.monotonic()
                and pending.artwork.id == artwork
                else None
            )
        if art is None or not _permitted(scope, art, display=True):
            raise CommunityError("expired")
        return art.source, art.media
