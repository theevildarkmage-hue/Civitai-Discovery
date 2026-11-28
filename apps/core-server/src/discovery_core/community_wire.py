"""Fixed Community operations and independent Civitai artwork verification."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event
from typing import Literal
from urllib.parse import urlencode

from .archive import LEVELS, approved_preview
from .civitai_gateway import bounded_int, bounded_text
from .content_policy import ArtworkTags, normalize_artwork_tags
from .identity_models import CloudGrant
from .identity_transport import (
    SESSION,
    DiscoveryEdge,
    IdentityDenied,
    IdentityUnavailable,
    Transport,
    token,
)
from .listing_evidence import observed_model
from .social_gateway import SocialError, SocialGateway

EdgeOperation = Literal["status", "gallery", "verify", "recommend", "report"]
REPORT_REASONS = ("inappropriate", "abuse", "ownership", "unavailable")


class CommunityError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class CommunityWire:
    def __init__(self, edge: DiscoveryEdge, credential: Callable[[int], CloudGrant | None]):
        self.edge = edge
        self.credential = credential

    def request(
        self, owner: int, operation: EdgeOperation, fields: dict[str, object]
    ) -> dict[str, object]:
        grant = self.credential(owner)
        if grant is None:
            raise CommunityError("reconnect")
        try:
            result = self.edge.transport.exchange(
                "POST",
                self.edge.endpoint,
                body={**fields, "apiVersion": 1, "operation": operation},
                bearer=token(grant.session, SESSION),
                application_errors=True,
            )
        except IdentityDenied:
            raise CommunityError("reconnect") from None
        except IdentityUnavailable:
            raise CommunityError("unavailable") from None
        if result.get("apiVersion") != 1:
            raise CommunityError("unavailable")
        status = result.get("httpStatus")
        if status == 429:
            raise CommunityError("busy")
        fallback = "reconnect" if status == 401 else "denied" if status == 403 else "unavailable"
        code = result.get("code")
        if isinstance(code, str):
            raise CommunityError(
                {
                    "AUTH_REQUIRED": "reconnect",
                    "AUTH_EXPIRED": "reconnect",
                    "BETA_DISABLED": "unavailable",
                    "FORBIDDEN": "denied",
                    "SUBMITTER_BLOCKED": "denied",
                    "INVITATION_REQUIRED": "denied",
                    "INVITE_ONLY": "denied",
                    "INVITE_REVOKED": "denied",
                    "INVITE_EXPIRED": "denied",
                    "MEMBER_QUOTA": "member-quota",
                    "ARTIST_QUOTA": "creator-quota",
                    "CREATOR_QUOTA": "creator-quota",
                    "DUPLICATE": "duplicate",
                    "SELF_RECOMMENDATION": "own-artwork",
                    "INVALID_ARTWORK": "artwork-unavailable",
                    "UNVERIFIED_OWNER": "artwork-unavailable",
                    "INVALID_RATING": "artwork-unavailable",
                    "CONTENT_FILTERED": "artwork-unavailable",
                    "INVALID_REQUEST": "invalid-request",
                    "RATE_LIMITED": "busy",
                    "READ_ONLY": "read-only",
                }.get(code, fallback)
            )
        if status is not None:
            raise CommunityError(fallback)
        return result


@dataclass(frozen=True)
class CommunityArt:
    id: int
    creator: int
    username: str
    media: Literal["image", "video"]
    rating: int
    source: str
    tags: ArtworkTags | None
    created_day: str | None = None
    base_model: str | None = None


class CommunityArtwork(SocialGateway):
    def lookup(
        self,
        artwork: int,
        owner: int,
        allowed: Callable[[], bool],
        deadline: float,
        *,
        tags: bool,
    ) -> CommunityArt | None:
        stop = Event()
        if not allowed() or time.monotonic() >= deadline:
            raise CommunityError("unavailable")
        access = self.credential()
        if access is None or access[0] != owner:
            raise CommunityError("reconnect")
        try:
            listing_url = "https://civitai.red/api/v1/images?" + urlencode(
                {"imageId": artwork, "limit": 1, "browsingLevel": 31}
            )
            listing = Transport(self.engine).exchange("GET", listing_url, bearer=access[1])
            items = listing.get("items")
            if (
                not isinstance(items, list)
                or len(items) != 1
                or not isinstance(row := items[0], dict)
            ):
                return None
            if bounded_int(row.get("id")) != artwork or row.get("unavailable") is True:
                return None
            media = row.get("type")
            rating = bounded_int(row.get("browsingLevel"))
            source = bounded_text(row.get("url"), 2048)
            username = bounded_text(row.get("username"), 200)
            if (
                media not in ("image", "video")
                or rating not in LEVELS.values()
                or not source
                or not approved_preview(source)
                or not username
            ):
                return None
            detail = self._extract(
                self._wire(
                    "image.get",
                    {"input": json.dumps({"json": {"id": artwork}}, separators=(",", ":"))},
                    owner,
                    stop,
                    deadline,
                    allowed,
                ),
                optional=True,
            )
            if (
                not isinstance(detail, dict)
                or bounded_int(detail.get("id")) != artwork
                or detail.get("type", media) != media
                or detail.get("nsfwLevel") != rating
                or detail.get("availability") != "Public"
                or detail.get("ingestion") != "Scanned"
                or detail.get("needsReview") is not None
                or detail.get("blockedFor")
                or not isinstance(author := detail.get("user"), dict)
                or (creator := bounded_int(author.get("id"))) is None
                or author.get("username") != username
                or author.get("deletedAt")
            ):
                return None
            published = detail.get("publishedAt")
            if not isinstance(published, str):
                return None
            stamp = datetime.fromisoformat(published)
            if stamp.tzinfo is None or stamp > datetime.now(UTC):
                return None
            created = detail.get("createdAt")
            artwork_stamp = stamp
            if isinstance(created, str) and len(created) <= 64:
                try:
                    candidate = datetime.fromisoformat(created)
                    if candidate.tzinfo is not None and candidate <= stamp:
                        artwork_stamp = candidate
                except ValueError:
                    pass
            tag_set = None
            if tags:
                raw = self.trait_batch(
                    "tag.getVotableTags", (artwork,), owner, stop, deadline, allowed
                )
                tag_set = normalize_artwork_tags(raw[0])
            assert rating is not None
            return CommunityArt(
                artwork,
                creator,
                username,
                media,
                rating,
                source,
                tag_set,
                artwork_stamp.astimezone(UTC).date().isoformat(),
                observed_model(detail.get("baseModel")) or observed_model(row.get("baseModel")),
            )
        except IdentityUnavailable, SocialError:
            raise CommunityError("unavailable") from None
        except IdentityDenied:
            raise CommunityError("reconnect") from None
        except ValueError:
            return None
