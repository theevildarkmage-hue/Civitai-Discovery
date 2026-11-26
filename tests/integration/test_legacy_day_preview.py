import sqlite3
from datetime import date
from pathlib import Path

from discovery_core.archive import Archive
from legacy_day_preview import blob_target, seed_preview


def test_selective_preview_is_read_only_and_does_not_import_private_fields(tmp_path: Path) -> None:
    source = tmp_path / "v3-history.sqlite3"
    image_url = "https://image.civitai.com/sample/width=900/example.jpg"
    with sqlite3.connect(source) as db:
        db.execute("""CREATE TABLE images (
            id INTEGER, username TEXT, created_at TEXT, url TEXT, type TEXT,
            browsing_level INTEGER, local_date TEXT, base_model TEXT, stats TEXT, prompt TEXT
        )""")
        data = [
            (
                1,
                "Aster",
                "2026-11-25T06:30:00Z",
                image_url,
                "image",
                1,
                "2026-11-25",
                "SDXL",
                '{"likeCount": 11, "fake":1000}',
                "private fixture field",
            ),
            (
                2,
                "Birch",
                "2026-11-24T06:30:00Z",
                image_url,
                "image",
                1,
                "2026-11-24",
                "SDXL",
                "{}",
                "private fixture field",
            ),
            (
                3,
                "Cedar",
                "2026-11-25T06:30:00Z",
                image_url,
                "video",
                16,
                "2026-11-25",
                "SDXL",
                "{}",
                "private fixture field",
            ),
        ]
        db.executemany("INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?)", data)
    original = source.read_bytes()
    archive = Archive(tmp_path / "isolated.sqlite")
    result = seed_preview(source, archive, date(2026, 11, 25))
    assert source.read_bytes() == original
    assert result.row_count == 2
    assert result.public_sources == {"https://image.civitai.com/sample/width=512/example.jpg"}
    with archive.connection() as db:
        rows = db.execute(
            "SELECT id,reactions,thumbnail,stats FROM metadata ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (1, 11, next(iter(result.public_sources)), '{"likeCount":11}'),
            (3, 0, None, "{}"),
        ]
    assert b"private fixture field" not in archive.path.read_bytes()


def test_preview_redirect_is_limited_to_the_public_civitai_blob_bucket() -> None:
    valid = "https://blobs-b2.civitai.com/file/blobs-managed-public/a/sample.jpg"
    assert blob_target(valid) == valid
    for invalid in (
        valid.replace("blobs-b2.civitai.com", "example.invalid"),
        valid.replace("https://", "http://"),
        valid.replace("/a/", "/%2e%2e/"),
        valid + "?token=opaque",
        valid.replace("blobs-managed-public", "private"),
        valid.replace("blobs-b2", "user@blobs-b2"),
        valid.replace(".com/", ".com:443/"),
    ):
        assert blob_target(invalid) is None
