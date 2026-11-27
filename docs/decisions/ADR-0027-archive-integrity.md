# ADR-0027 — Verify archive receipts and repair scoped membership

Status: adopted for D06.

The v3 fixture shows that a half-day can accidentally inherit full-day bounds. The explicit legacy repair removed wrong half-day links while preserving artwork and full-day data. v4 has no separate materialized all-day publication. Its canonical half-day receipts and unique artwork table support the full-day query, and ranking is recomputed from current eligible timestamps.

Treat a malformed receipt as partial on calendar, startup, Storage, and build projections. Do not fetch with incorrect stored bounds. The SQL predicate runs on receipts, not the artwork table. For new pages, require a lower-bound witness from the selected rating. A different rating's metadata is not proof that the requested feed was traversed. Membership uses the current approved classification and timestamp. A newer reclassification retires the prior canonical link in the same write. Stale retries cannot alter a completed or changed checkpoint.

The current owner can check a selected finished period in Storage. The check is read-only, bounded and requires no provider. An explicitly confirmed repair takes the existing collection reservation and rechecks current authority. It removes only wrong or orphaned links, adds missing links for locally saved records with known archive provenance, and reopens any disproven coverage receipt for collection. It never deletes artwork or publishes a new complete receipt. A read-only check remains available in Safe Mode. A damaged SQLite file still requires a verified manual backup, not an automatic rewrite.

Core owns the fixed archive fields, transaction, and authority. The shared SDK owns the dialog and results. The trusted shell cannot select a database path or export individual artwork. Feature packages receive no new capability.
