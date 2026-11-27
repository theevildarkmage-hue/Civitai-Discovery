"""Shared resumable upload collection for Profile analysis and Gallery preparation."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from typing import TYPE_CHECKING

from .profile_uploads import ProfileUploads, UploadSummary, normalize_upload
from .social_gateway import MAX_PAGES, SocialError

if TYPE_CHECKING:
    from .recommendations import Context


def collect_upload_history(
    archive: ProfileUploads,
    context: Context,
    mask: int,
    admitted: Callable[[], AbstractContextManager[None]],
    *,
    page_size: int,
    parse: Callable[[object, int], tuple[list[dict[str, object]], int | str | None]],
    reserve: int = 14,
) -> UploadSummary:
    owner = context.owner
    with archive.jobs.collecting():
        with admitted():
            state = archive.begin(owner, mask)
        finished = False
        deadline = min(context.deadline - reserve, time.monotonic() + 75)
        for _ in range(MAX_PAGES - state.pages):
            query: dict[str, object] = {
                "limit": page_size,
                "period": "AllTime",
                "sort": "Newest",
                "include": ["tags"],
                "userId": owner,
                "publishedOnly": True,
                "includeBaseModel": True,
                "browsingLevel": mask,
            }
            if state.cursor is not None:
                query["cursor"] = state.cursor
            try:
                rows, cursor = parse(
                    context.gateway.taste_listing(
                        query, owner, context.stop, deadline, context.allowed
                    ),
                    page_size,
                )
                normalized = [normalize_upload(row, owner, mask) for row in rows]
                with admitted():
                    state = archive.append(state, normalized, cursor)
            except SocialError as error:
                if str(error) in {"account-unavailable", "provider-busy"}:
                    raise
                break
            if state.cursor is None:
                finished = True
                break
        with admitted():
            result = archive.summary(owner, mask)
            if result is None:
                raise SocialError("snapshot-shape")
            return result if finished else replace(result, covered=False)
