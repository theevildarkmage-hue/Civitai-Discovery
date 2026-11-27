import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Event

from discovery_core.archive import Archive
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.legacy_archive import legacy_preview, migrate_legacy
from legacy_source_fixture import seed_legacy_source


def test_imported_popular_uses_legacy_totals_not_partial_reaction_components(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(source)) as legacy:
        seed_legacy_source(legacy)
        legacy.execute("DELETE FROM block_images")
        legacy.execute("DELETE FROM images")
        entries = [
            (1, "MIXED", 1, {"reactionCount": 7}),
            (2, "Mixed", 1, {"reactionCount": 7, "likeCount": 2, "privateField": 999}),
            (3, "Aster", 1, {"reactionCount": 14}),
            (4, "Zeta", 1, {"reactionCount": 14}),
            (5, "Mixed", 4, {"reactionCount": 4000}),
            (6, "Confirmed Zero", 1, {"reactionCount": 0}),
            (7, "Malformed", 1, {"reactionCount": True, "likeCount": 3}),
        ]
        legacy.executemany(
            """INSERT INTO images VALUES(?,'2024-11-03',?,'2024-11-03T12:00:00Z',
                'https://image.civitai.com/fixture/synthetic.png','image',?,100,200,'Pony',?,NULL)""",
            [(ident, name, rating, json.dumps(stats)) for ident, name, rating, stats in entries],
        )
        legacy.executemany(
            "INSERT INTO block_images VALUES('2024-11-03',?)", [(row[0],) for row in entries]
        )
        legacy.commit()
    prior = source.read_bytes()
    archive = Archive(tmp_path / "new" / "archive.sqlite")
    migrate_legacy(source, archive, legacy_preview(source, archive), Event(), lambda: True)
    assert source.read_bytes() == prior
    data = ArchiveGallery(archive).popular(
        GalleryWindow(date(2024, 11, 3), "all", "Pony"), ["PG"], 0, False
    )
    cards = data["cards"]
    assert isinstance(cards, list)
    assert [(card["id"], card["creator"], card["works"], card["reactions"]) for card in cards] == [
        (3, "Aster", 1, 14),
        (2, "Mixed", 2, 14),
        (4, "Zeta", 1, 14),
        (7, "Malformed", 1, 3),
        (6, "Confirmed Zero", 1, 0),
    ]
    assert cards[1]["stats"] == {"likeCount": 2} and "privateField" not in str(data)
