# P4 — SQLite, listing gateway and storage

Gate: PASS for P4 local functionality. Live Supabase remains deferred at the owner's direction. This gate used synthetic listings and a real local SQLite and browser session. It is not evidence of actual Civitai listing completeness or hosted enrollment.

Implemented an account-scoped fixed-host listing gateway, adaptive pacing and shared backoff, account-keyed request cache, in-flight deduplication, a durable 12/24-hour scheduler, manual backfill and pause/retry, SQLite schema and filtered preview reads, retention preview, verified manual backups, explicit restore and backup deletion. Data remains in core when no optional apps are installed. SDK-level scope enforcement remains P5.

Adapted legacy V1 partitioned feeds, bounded cursors, timestamp semantics, restart-safe checkpoints and conservative incomplete history. Tests verify 11-hour/13-hour Chicago morning windows, duplicate IDs and cursors, invalid/unavailable media not exposed, guarded partial coverage, database integrity and concurrent writes. Range-based browser search fallback and per-module permissions are not part of this core storage checkpoint.

## Verification

- `uv run --locked python scripts/verify.py`, exit 0, 42 tests passed with accumulated P1–P3 coverage; lint, format, type, architecture/privacy and Vite build passed. No hosted Supabase calls.
- `uv build --no-sources`, exit 0. Python and npm dependency audits completed with no known findings. The editable local application was excluded from the Python package audit by design.
- `uv run --locked python scripts/p4_benchmark.py`, exit 0. Windows x64, Ryzen 9 7950X3D, 63.1 GiB RAM, SQLite 3.53.1. With one million synthetic records and 80 warm, 50-row keyset reads, median 1.576 ms and p95 2.321 ms. The planner used `metadata_created` with a bounded time-prefix search. This is a database measurement, not HTTP latency or the P9 10M/low-memory gate. See artifacts/p4/benchmark/result.json.
- Real Chromium drove storage at 1440×900, 768×1024 and 390×844. Exercised empty state, editable interval and reload, backfill, pause and resume, complete coverage, manual backup, restore confirmation, retention preview and persisted counts. Verified local network only and no unexpected browser errors. Inspected nine screenshots under artifacts/p4/storage. Moved feedback next to the triggering action after the first review showed mobile feedback below the fold. Retested and re-inspected.

Next: P5 SDK, a bounded extension runtime, scoped permissions, reusable UI and independent sample apps.
