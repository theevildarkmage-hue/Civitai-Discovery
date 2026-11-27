# ADR-0004 — Archive and collection coverage

Status: accepted for P4.

One local SQLite database owns metadata, feed checkpoints, immutable window boundaries and scheduling. Use SQLite 3.51.3 or newer to avoid the published WAL fix gap. Use WAL with bounded busy timeout, foreign keys, serialized writes and transactional schema versions. Never copy a WAL database file for backup. The archive has a distinct application ID and validates full schema, database integrity and referential integrity before restoring with SQLite's backup operation.

Adapt the legacy V1 cursor source rather than embedding a search key. Retain five separate browsing-level feeds and Chicago morning/evening windows. Convert to UTC milliseconds at the archive boundary so DST days retain their actual duration. A day is complete only after both windows for all five configured feeds have crossed the lower time bound, not because a cursor is missing. Each accepted page and checkpoint share a transaction. Jobs persist partial rows and cursors, retry with a budget, and remain incomplete when the provider does not traverse far enough. Archive authorized listing metadata without storing media blobs or changing collection scope when display preferences change. Treat unknown and unavailable separately.

The scheduler asks for a credential only when collection work is due. All listing requests use a fixed Civitai HTTPS origin, deny redirects and cap size, concurrency and elapsed time. Backoff applies to both request lanes, reserving independent room for interactive reads. Cache and coalescing are account-scoped. The fixed host does not grant modules arbitrary egress, and P5/P6 own permission quotas for module-level operations and external services.

Retain the all-authorized collection default. The owner may explicitly narrow future collection to PG and PG-13 or through R, independently of preview ratings. Queue and resume only the selected feeds and apply the current selection before each subsequent provider page. Keep saved metadata and unselected checkpoints intact, including previously prepared or paused feeds. Storage reports completeness for both halves of the day at the selected collection levels. Daily Gallery still reports coverage for its own preview projection.

[SQLite WAL documentation](https://www.sqlite.org/wal.html) [SQLite online backup API](https://www.sqlite.org/backup.html)
