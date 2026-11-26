from datetime import date
from pathlib import Path

from discovery_core.archive import UPSERT, Archive, Artwork, Window

DAY = date(2024, 11, 3)
CDN = "https://image.civitai.com/fixture/sample.png"
VIDEO = "https://image.civitai.com/fixture/sample.webm"


def gallery_fixture(root: Path) -> Archive:
    archive = Archive(root / "archive.sqlite")
    morning, evening = Window.on(DAY, "morning"), Window.on(DAY, "evening")
    archive.queue([morning, evening])
    start = morning.start_ms
    rows = [
        Artwork(
            1,
            start + 1,
            "DAILYTOTAL",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="available",
            reactions=60,
        ),
        Artwork(
            2,
            start + 2,
            "DailyTotal",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="available",
            reactions=60,
        ),
        Artwork(
            3,
            start + 3,
            "SingleHit",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="available",
            reactions=100,
        ),
        Artwork(
            4,
            start + 4,
            "NewestTie",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="available",
            reactions=120,
        ),
        Artwork(
            5,
            evening.start_ms,
            "EveningCreator",
            media_type="video",
            rating=1,
            thumbnail=VIDEO,
            availability="available",
            reactions=5,
        ),
        Artwork(
            6,
            evening.end_ms,
            "OutsideCreator",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="available",
            reactions=99999,
        ),
        Artwork(
            7,
            start + 100,
            "RestrictedCreator",
            media_type="image",
            rating=16,
            thumbnail=CDN,
            availability="available",
            reactions=200,
        ),
        Artwork(
            8,
            start + 101,
            "UnknownRating",
            media_type="image",
            thumbnail=CDN,
            availability="available",
            reactions=99999,
        ),
        Artwork(
            9,
            start + 102,
            "UnavailableCreator",
            media_type="image",
            rating=1,
            thumbnail=CDN,
            availability="unavailable",
            reactions=99999,
        ),
        *[
            Artwork(
                number,
                start + number,
                f"Extra {number}",
                media_type="image",
                rating=1,
                availability="available",
            )
            for number in range(10, 23)
        ],
    ]
    with archive.write() as db:
        db.executemany(UPSERT, [row.columns("synthetic", 1) for row in rows])
        db.execute("UPDATE feeds SET status='complete' WHERE rating IN (1,2)")
    return archive
