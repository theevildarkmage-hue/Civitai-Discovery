"""Synthetic one-million-record archive benchmark. Only creates fresh ignored artifacts."""

import json
import platform
import sqlite3
import statistics
import time
from pathlib import Path

from discovery_core.archive import Archive

ROOT = Path("artifacts/p4/benchmark")
DB = ROOT / "synthetic.sqlite"
ROWS = 1_000_000


def main() -> None:
    if DB.exists():
        raise SystemExit("Move the previous synthetic benchmark aside before repeating.")
    archive = Archive(DB)
    started = time.perf_counter()
    with archive.write() as connection:
        connection.execute(
            """WITH RECURSIVE seq(id) AS (
                SELECT 1 UNION ALL SELECT id+1 FROM seq WHERE id<?
            ) INSERT INTO metadata(
                id, created_ms, creator, media_type, rating, thumbnail, availability,
                reactions, model_versions, stats, provenance, observed_at
            )
            SELECT id, 1780000000000 + id, 'Synthetic', 'image',
                CASE id%5 WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 4 WHEN 3 THEN 8 ELSE 16 END,
                'https://image.civitai.com/fixture/sample.webp',
                'available', 0, '[]', '{}', 'benchmark', 1780000000 FROM seq""",
            (ROWS,),
        )
        connection.execute("ANALYZE")
    inserted = time.perf_counter() - started
    elapsed = []
    for i in range(80):
        before = (1780000000000 + ROWS - i * 41, ROWS)
        sample = time.perf_counter()
        rows = archive.previews(["PG", "PG-13"], before=before)
        assert len(rows) == 50
        elapsed.append((time.perf_counter() - sample) * 1000)
    with archive.connection() as connection:
        plan = list(
            connection.execute(
                """EXPLAIN QUERY PLAN SELECT id,created_ms,creator,media_type,rating,thumbnail,
                availability FROM metadata WHERE rating IN (1,2)
                AND media_type IN ('image','video') AND availability='available'
                AND thumbnail IS NOT NULL AND (created_ms,id)<(1780001000000,1000000)
                ORDER BY created_ms DESC,id DESC LIMIT 50"""
            )
        )
    evidence = {
        "os": platform.system(),
        "architecture": platform.machine(),
        "sqlite": sqlite3.sqlite_version,
        "records": ROWS,
        "bytes": DB.stat().st_size,
        "seedSeconds": round(inserted, 3),
        "samples": len(elapsed),
        "medianMs": round(statistics.median(elapsed), 3),
        "p95Ms": round(statistics.quantiles(elapsed, n=20)[18], 3),
        "queryPlan": [row[3] for row in plan],
    }
    (ROOT / "result.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence))


if __name__ == "__main__":
    main()
