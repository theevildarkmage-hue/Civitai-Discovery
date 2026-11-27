import json
from dataclasses import replace
from pathlib import Path

import pytest
from discovery_core.archive import UPSERT, Archive, ArchiveError, Artwork
from discovery_core.archive_observations import (
    OBSERVATION_KEY,
    inspect_observation,
    store_observations,
    targets_for,
)


def test_verified_public_observation_enriches_without_moving_or_creating_artwork(
    tmp_path: Path,
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    saved = Artwork(
        7, 500, "Orchid", 129, media_type="image", rating=2, availability="available", reactions=31
    )
    with archive.write() as db:
        db.execute(UPSERT, saved.columns("fixture", 12))
    target = targets_for(archive, (7, 8))[7]
    clean = {
        "id": 7,
        "availability": "Public",
        "ingestion": "Scanned",
        "user": {"id": 129, "username": "orChid"},
        "nsfwLevel": 2,
        "stats": {
            "likeCountAllTime": 8,
            "heartCountAllTime": 3,
            "laughCountAllTime": 0,
            "cryCountAllTime": 0,
        },
        "baseModel": ["Pony", "SDXL 1.0"],
        "hash": "synthetic-hash",
        "createdAt": "2026-02-01T00:10:00Z",
        "meta": {"prompt": "Some synthetic prompt text"},
    }
    observation = inspect_observation(clean, target)
    assert observation is not None
    assert inspect_observation({**clean, "nsfwLevel": 4}, target) is None
    assert inspect_observation({**clean, "availability": "Private"}, target) is None
    assert inspect_observation({**clean, "id": 8}, target) is None
    assert inspect_observation({**clean, "user": {"id": 456, "username": "Orchid"}}, target) is None

    allowed = iter([True, False])
    with pytest.raises(ArchiveError, match="authority was retired"):
        store_observations(
            archive, (observation,), 21, lambda: next(allowed), allow_model_change=True
        )
    with archive.connection() as db:
        assert db.execute("SELECT visual_hash FROM metadata WHERE id=7").fetchone()[0] is None

    assert (
        store_observations(archive, (observation,), 21, lambda: True, allow_model_change=True) == 1
    )
    assert store_observations(archive, (observation,), 20, lambda: True) == 0
    with archive.connection() as db:
        row = db.execute(
            "SELECT created_ms,reactions,base_model,visual_hash,stats FROM metadata"
        ).fetchone()
        assert tuple(row[:4]) == (500, 11, "Pony | SDXL 1.0", "synthetic-hash")
        assert json.loads(row[4]) == {
            "likeCount": 8,
            "heartCount": 3,
            "laughCount": 0,
            "cryCount": 0,
            OBSERVATION_KEY: 21,
        }
        assert db.execute("SELECT COUNT(*) FROM metadata").fetchone()[0] == 1

    incomplete = inspect_observation({**clean, "stats": {"heartCountAllTime": 99}}, target)
    assert incomplete is not None and incomplete.reaction_total is None
    assert store_observations(archive, (incomplete,), 22, lambda: True) == 1
    with archive.connection() as db:
        assert db.execute("SELECT reactions FROM metadata WHERE id=7").fetchone()[0] == 11

    # A newer listing for the same work does not erase already verified counts,
    # dimensions and the visual hash when it omits optional fields.
    with archive.write() as db:
        db.execute(
            UPSERT,
            replace(saved, reactions=1, stats=(("heartCount", 1),)).columns(
                "civitai-listing-v1", 22
            ),
        )
        current = db.execute("SELECT reactions,base_model,visual_hash FROM metadata").fetchone()
        assert tuple(current) == (11, "Pony | SDXL 1.0", "synthetic-hash")
        db.execute(UPSERT, replace(saved, rating=16, reactions=0).columns("civitai-listing-v1", 23))
        current = db.execute("SELECT reactions,base_model,visual_hash FROM metadata").fetchone()
        assert tuple(current) == (0, None, None)

    assert store_observations(archive, (observation,), 23, lambda: True) == 0
