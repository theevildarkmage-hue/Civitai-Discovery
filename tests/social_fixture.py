from collections.abc import Callable
from pathlib import Path

import httpx
from discovery_core.archive import Archive
from gallery_fixture import gallery_fixture

OWNER = 334
FOLLOWED = 335
REACTED = 336


def personal_archive(path: Path) -> Archive:
    archive = gallery_fixture(path)
    with archive.write() as db:
        db.executemany(
            "UPDATE metadata SET creator_id=? WHERE id=?",
            [(OWNER, 10), (FOLLOWED, 11), (REACTED, 12), (999, 13)],
        )
        # No archive-side creator id, so the reacted creator's known name is used.
        db.execute("UPDATE metadata SET creator='Legacy Alias' WHERE id=14")
        db.execute("UPDATE metadata SET creator='Former Spelling' WHERE id=11")
    return archive


def envelope(value: object) -> httpx.Response:
    return httpx.Response(200, json={"result": {"data": {"json": value}}})


def reacted_work(image: int = 55, owner: int = OWNER) -> dict[str, object]:
    return {
        "id": image,
        "user": {"id": REACTED, "username": "Legacy Alias"},
        "reactions": [{"reaction": "Heart", "userId": owner}],
    }


def credentials() -> tuple[int, str]:
    return OWNER, "synthetic-civitai-grant"


def provider(calls: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
    def read(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/user.getFollowingUsers"):
            return envelope([FOLLOWED])
        return envelope({"items": [reacted_work()], "nextCursor": None})

    return read
