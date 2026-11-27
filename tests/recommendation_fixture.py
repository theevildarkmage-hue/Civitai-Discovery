import json
from pathlib import Path

import httpx
from discovery_core.archive import Archive
from social_fixture import FOLLOWED, OWNER, REACTED, envelope, personal_archive, reacted_work


def archive_with_recommendations(root: Path) -> Archive:
    archive = personal_archive(root)
    with archive.write() as db:
        db.executemany(
            "UPDATE metadata SET creator_id=? WHERE id=?",
            [(701, 1), (701, 2), (702, 3), (700, 4), (703, 5)],
        )
        db.execute("UPDATE metadata SET thumbnail=NULL")
    return archive


def recommendation_provider(request: httpx.Request) -> httpx.Response:
    assert request.url.host == "civitai.red"
    assert request.method == "GET" and "cookie" not in request.headers
    if request.url.path.endswith("user.getFollowingUsers"):
        return envelope([FOLLOWED])
    if request.url.path.endswith("image.getInfinite"):
        payload = json.loads(request.url.params["input"])["json"]
        if "reactions" in payload:
            items = [
                {**reacted_work(ident), "tags": [{"name": "luminous"}]} for ident in range(101, 104)
            ]
            return envelope({"items": items, "nextCursor": None})
        if "userId" in payload:
            assert payload["userId"] == OWNER and payload["publishedOnly"] is True
            assert payload["includeBaseModel"] is True
            items = [
                {
                    "id": ident,
                    "user": {"id": OWNER},
                    "tags": [{"name": "luminous"}],
                    "modelVersionIds": [555],
                }
                for ident in range(104, 107)
            ]
            return envelope({"items": items, "nextCursor": None})
        return envelope(
            {
                "items": [{"id": 109, "tags": [{"name": "different"}]}],
                "nextCursor": None,
            }
        )
    payload = json.loads(request.url.params["input"])
    assert request.url.params["batch"] == "1"
    calls = request.url.path.split("/")[-1].split(",")
    assert len(calls) == len(payload) and 1 <= len(calls) <= 12
    status = 200
    reply: list[dict[str, object]] = []
    result: object
    counts = {OWNER: 1, FOLLOWED: 5, REACTED: 30, 701: 1000, 702: 999, 703: 0}
    for index, call in enumerate(calls):
        details = payload[str(index)]["json"]
        if call == "tag.getVotableTags":
            ident = details["id"]
            assert details["type"] == "image"
            result = [{"name": "luminous"}] if ident in (3, 12) else []
        elif call == "image.getResources":
            ident = details["id"]
            result = [{"imageId": ident, "detected": ident == 3, "modelVersionId": 555}]
        else:
            assert call == "user.getCreator"
            ident = details.get("id")
            if ident is None:
                # No additional public usernames in this synthetic response.
                assert isinstance(details["username"], str)
            if ident not in counts:
                status = 207
                reply.append({"error": {"json": {"data": {"code": "NOT_FOUND"}}}})
                continue
            result = {"id": ident, "stats": {"followerCountAllTime": counts[ident]}}
        reply.append({"result": {"data": {"json": result}}})
    return httpx.Response(status, json=reply)
