"""Staged, idempotent transfer of safe v3 archive metadata into the local store."""

import json
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Literal

from .archive import (
    CHICAGO,
    DDL,
    LEGACY_RECEIPT_SCHEMA,
    UPSERT,
    Archive,
    ArchiveError,
    Artwork,
    CoverageError,
    Window,
    approved_preview,
    unix_milliseconds,
)
from .civitai_gateway import bounded_int, bounded_text
from .legacy_archive_source import (
    LegacyPlan,
    LegacySourceError,
    _table_columns,
    inspect_legacy,
    legacy_windows,
    open_legacy,
)
from .listing_evidence import (
    COUNT_LIMIT,
    REACTION_KEYS,
    observed_counts,
    observed_hash,
    observed_model,
)

CHUNK = 512
MAX_ROWS = 15_000_000
RECEIPTS = LEGACY_RECEIPT_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS", 1)
MEMBERSHIP = next(sql for sql in DDL if sql.startswith("CREATE TABLE membership "))
OPTIONAL_COLUMNS = (
    "post_id",
    "creator_id",
    "width",
    "height",
    "base_model",
    "model_version_ids",
    "stats",
    "visual_hash",
)
INSERT_METADATA = UPSERT.split("ON CONFLICT", 1)[0].replace(
    "INSERT INTO", "INSERT OR IGNORE INTO", 1
)


class MigrationCanceled(RuntimeError):
    pass


@dataclass(frozen=True)
class LegacyResult:
    visited: int = 0
    added: int = 0
    existing: int = 0
    skipped: int = 0
    quarantined: int = 0
    feeds: int = 0
    memberships: int = 0
    already_imported: bool = False

    def projection(self) -> dict[str, object]:
        return asdict(self)


def _read_json(raw: object) -> object:
    if not isinstance(raw, str) or len(raw) > 16_384:
        return None
    try:
        return json.loads(raw)
    except ValueError, TypeError, RecursionError:
        return None


def _rows(db: sqlite3.Connection, plan: LegacyPlan) -> Iterator[list[sqlite3.Row]]:
    optional = ",".join(
        f"i.{name}" if name in plan.columns else f"NULL AS {name}" for name in OPTIONAL_COLUMNS
    )
    members = "3 AS membership_mask"
    if plan.membership == "reuse":
        members = """CASE WHEN EXISTS(SELECT 1 FROM block_images b WHERE b.image_id=i.id
            AND b.block_key=substr(i.local_date,1,10)) THEN 3 ELSE
            EXISTS(SELECT 1 FROM block_images b WHERE b.image_id=i.id
            AND b.block_key=substr(i.local_date,1,10)||'#morning') +
            2*EXISTS(SELECT 1 FROM block_images b WHERE b.image_id=i.id
            AND b.block_key=substr(i.local_date,1,10)||'#evening') END AS membership_mask"""
    fixture = "0 AS fixture"
    if "image_id" in _table_columns(db, "fixture_archive_images"):
        fixture = "EXISTS(SELECT 1 FROM fixture_archive_images f WHERE f.image_id=i.id) AS fixture"
    # Fetch once through the source image table. Reused membership is proven with
    # key lookups, not an UPDATE or a second image-sized membership backfill.
    listing = db.execute(
        f"""SELECT i.id,i.local_date,i.username,i.created_at,i.url,i.type,i.browsing_level,
            {optional},{members},{fixture} FROM images i ORDER BY i.id"""  # noqa: S608
    )
    while rows := listing.fetchmany(CHUNK):
        yield rows


def _converted(row: sqlite3.Row) -> tuple[Artwork, Window] | None:
    if row["fixture"] or not row["membership_mask"]:
        return None
    ident = bounded_int(row["id"])
    author = bounded_text(row["username"], 200)
    if ident is None or author is None:
        return None
    try:
        timestamp = unix_milliseconds(row["created_at"])
        local = datetime.fromtimestamp(timestamp / 1000, CHICAGO)
    except CoverageError, OSError, ValueError, OverflowError:
        return None
    raw_day = row["local_date"]
    if not isinstance(raw_day, str) or raw_day[:10] != local.date().isoformat():
        # Do not silently move artwork between previously served archive dates.
        return None
    morning = local.hour < 12
    if not row["membership_mask"] & (1 if morning else 2):
        return None
    source = approved_preview(bounded_text(row["url"], 2048))
    if isinstance(row["url"], str) and "/community-fixture.svg" in row["url"]:
        return None
    kind: Literal["image", "video", "unknown"] = (
        "image" if row["type"] == "image" else "video" if row["type"] == "video" else "unknown"
    )
    classification = bounded_int(row["browsing_level"])
    rating = classification if classification in (1, 2, 4, 8, 16) else None
    legacy_stats = _read_json(row["stats"])
    stats = observed_counts(legacy_stats, accrued=False)
    # v3 ranked its selected archive by the saved public total, which can
    # survive when only some individual counters are present.
    explicit = (
        bounded_int(legacy_stats.get("reactionCount"), zero=True)
        if isinstance(legacy_stats, dict)
        else None
    )
    total = (
        explicit
        if explicit is not None and explicit <= len(REACTION_KEYS) * COUNT_LIMIT
        else sum(stats.get(key, 0) for key in REACTION_KEYS)
    )
    versions = _read_json(row["model_version_ids"])
    return (
        Artwork(
            ident,
            timestamp,
            author,
            bounded_int(row["creator_id"]),
            bounded_int(row["post_id"]),
            kind,
            rating,
            source,
            "available" if source and rating and kind != "unknown" else "unknown",
            observed_hash(row["visual_hash"]),
            bounded_int(row["width"]),
            bounded_int(row["height"]),
            total,
            observed_model(row["base_model"]),
            tuple(
                dict.fromkeys(
                    version for val in versions[:32] if (version := bounded_int(val)) is not None
                )
            )
            if isinstance(versions, list)
            else (),
            tuple(stats.items()),
        ),
        Window.on(local.date(), "morning" if morning else "evening"),
    )


def _receipts(db: sqlite3.Connection, table: str) -> bool:
    return (
        db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
        is not None
    )


def import_history(archive: Archive, fingerprint: str) -> LegacyResult | None:
    with archive.connection() as db:
        db.execute("BEGIN")
        if not _receipts(db, "legacy_archive_receipts") or not _receipts(db, "membership"):
            return None
        prior = db.execute(
            "SELECT * FROM legacy_archive_receipts WHERE source=?", (fingerprint,)
        ).fetchone()
        if prior is None or (
            prior["memberships"]
            and db.execute("SELECT 1 FROM membership LIMIT 1").fetchone() is None
        ):
            return None
        return LegacyResult(
            prior["visited"],
            prior["added"],
            prior["existing"],
            prior["skipped"],
            prior["quarantined"],
            prior["feeds"],
            prior["memberships"],
            True,
        )


def _check(stop: Event, allowed: Callable[[], bool]) -> None:
    if stop.is_set() or not allowed():
        raise MigrationCanceled("The import stopped before publishing changes.")


def legacy_preview(source: Path, archive: Archive) -> LegacyPlan:
    if source.samefile(archive.path):
        raise LegacySourceError("Choose a separate v3 source database.")
    with open_legacy(source) as (db, fingerprint):
        return inspect_legacy(db, fingerprint)


def _stage(
    db: sqlite3.Connection,
    plan: LegacyPlan,
    archive: Archive,
    stop: Event,
    allowed: Callable[[], bool],
    notify: Callable[[int], None],
) -> LegacyResult:
    visited = skipped = quarantined = 0
    known: set[tuple[str, str, int]] = set()
    with archive.write() as stage:
        for window, ratings, proven in legacy_windows(db):
            _check(stop, allowed)
            stage.executemany(
                """INSERT INTO feeds(day,segment,rating,start_ms,end_ms,status)
                    VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET status='complete'
                    WHERE excluded.status='complete'""",
                [
                    (
                        window.day,
                        window.segment,
                        rating,
                        window.start_ms,
                        window.end_ms,
                        "complete" if proven else "partial",
                    )
                    for rating in ratings
                ],
            )
            known.update((window.day, window.segment, rating) for rating in ratings)
        for batch in _rows(db, plan):
            _check(stop, allowed)
            visited += len(batch)
            if visited > MAX_ROWS:
                raise LegacySourceError("The selected archive exceeds this import size limit.")
            normalized = []
            memberships = []
            for row in batch:
                payload = _converted(row)
                if payload is None:
                    skipped += 1
                    continue
                item, window = payload
                normalized.append(item.columns("legacy-v3-archive", 0))
                if item.availability != "available":
                    quarantined += 1
                if item.rating is None:
                    continue
                key = window.day, window.segment, item.rating
                if key not in known:
                    stage.execute(
                        "INSERT INTO feeds(day,segment,rating,start_ms,end_ms,status) VALUES(?,?,?,?,?,'partial')",
                        (*key, window.start_ms, window.end_ms),
                    )
                    known.add(key)
                memberships.append((*key, item.id))
            stage.executemany(INSERT_METADATA, normalized)
            stage.executemany("INSERT OR IGNORE INTO membership VALUES(?,?,?,?)", memberships)
            notify(visited)
    return LegacyResult(visited=visited, skipped=skipped, quarantined=quarantined)


def _publish(
    archive: Archive,
    staging: Archive,
    plan: LegacyPlan,
    result: LegacyResult,
    stop: Event,
    allowed: Callable[[], bool],
) -> LegacyResult:
    added = existing = memberships = feeds = 0
    with staging.connection() as source, archive.write() as target:
        _check(stop, allowed)
        target.execute(RECEIPTS)
        if not _receipts(target, "membership"):
            target.execute(MEMBERSHIP)
        saved_feeds = source.execute("SELECT day,segment,rating,start_ms,end_ms,status FROM feeds")
        while rows := saved_feeds.fetchmany(CHUNK):
            _check(stop, allowed)
            target.executemany(
                """INSERT INTO feeds(day,segment,rating,start_ms,end_ms,status) VALUES(?,?,?,?,?,?)
                    ON CONFLICT DO UPDATE SET status='complete',due=0,attempts=0,problem=NULL
                    WHERE excluded.status='complete' AND feeds.status!='complete'
                    AND excluded.start_ms=feeds.start_ms AND excluded.end_ms=feeds.end_ms""",
                rows,
            )
            feeds += len(rows)
        listing = source.execute("SELECT * FROM metadata ORDER BY id")
        while rows := listing.fetchmany(CHUNK):
            _check(stop, allowed)
            before = target.total_changes
            target.executemany(INSERT_METADATA, rows)
            delta = target.total_changes - before
            added += delta
            existing += len(rows) - delta
        source_links = source.execute("SELECT day,segment,rating,image_id FROM membership")
        while rows := source_links.fetchmany(CHUNK):
            _check(stop, allowed)
            before = target.total_changes
            target.executemany(
                """INSERT OR IGNORE INTO membership
                    SELECT f.day,f.segment,f.rating,m.id FROM feeds f JOIN metadata m ON m.id=?4
                    WHERE f.day=?1 AND f.segment=?2 AND f.rating=?3 AND m.rating=f.rating
                    AND m.created_ms>=f.start_ms AND m.created_ms<f.end_ms""",
                rows,
            )
            memberships += target.total_changes - before
        _check(stop, allowed)
        done = replace(result, added=added, existing=existing, feeds=feeds, memberships=memberships)
        target.execute(
            "INSERT OR REPLACE INTO legacy_archive_receipts VALUES(?,?,?,?,?,?,?,?)",
            (
                plan.fingerprint,
                done.visited,
                added,
                existing,
                done.skipped,
                done.quarantined,
                feeds,
                memberships,
            ),
        )
        _check(stop, allowed)
    return done


def migrate_legacy(
    source: Path,
    archive: Archive,
    plan: LegacyPlan,
    stop: Event,
    allowed: Callable[[], bool],
    notify: Callable[[int], None] = lambda _: None,
) -> LegacyResult:
    _check(stop, allowed)
    if source.samefile(archive.path):
        raise LegacySourceError("Choose a separate v3 source database.")
    work_root = archive.path.parent
    if work_root.is_symlink() or work_root.is_junction():
        raise ArchiveError("The archive staging location is unavailable.")
    with ExitStack() as cleanup:
        with open_legacy(source) as (db, fingerprint):
            if inspect_legacy(db, fingerprint) != plan:
                raise LegacySourceError("The v3 source changed. Prepare another import preview.")
            if prior := import_history(archive, plan.fingerprint):
                return prior
            staging = cleanup.enter_context(
                tempfile.TemporaryDirectory(prefix=".legacy-import-", dir=work_root)
            )
            candidate = Archive(Path(staging) / "staging.sqlite")
            stats = _stage(db, plan, candidate, stop, allowed, notify)
        return _publish(archive, candidate, plan, stats, stop, allowed)
