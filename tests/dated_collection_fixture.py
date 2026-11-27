from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
from discovery_core.archive import Archive, Artwork, Window


def item(ident: int, ms: int, level: int = 1) -> dict[str, object]:
    return {
        "id": ident,
        "createdAt": datetime.fromtimestamp(ms / 1000, UTC).isoformat(),
        "username": "FixtureCreator",
        "url": "https://image.civitai.com/fixture/capture.png",
        "type": "image",
        "browsingLevel": level,
    }


def result(rows: list[dict[str, object]], cursor: str | None) -> httpx.Response:
    return httpx.Response(200, json={"items": rows, "metadata": {"nextCursor": cursor}})


def seed_archive_peers(archive: Archive, peers: Sequence[Window]) -> int:
    for index, prior in enumerate(peers):
        archive.queue((prior,), ratings=(1,))
        feed = archive.due(0, windows=(prior,))
        assert feed
        # Fifteen bounded pages create each peer through the normal writer.
        for batch in range(15):
            feed = archive.due(0, windows=(prior,))
            assert feed
            start = 2000 - (batch * 100)
            rows = [
                Artwork(
                    100_000 * (index + 1) + batch * 100 + n, prior.start_ms + start - n, rating=1
                )
                for n in range(99)
            ]
            if batch == 14:
                rows.append(Artwork(900 + index, prior.start_ms - 1, rating=1))
            assert archive.commit_page(
                feed, rows, f"next-{batch}", observed_at=0, ordered=True, covered=True
            ) is (batch == 14)
    return len(peers) * 15 * 99
