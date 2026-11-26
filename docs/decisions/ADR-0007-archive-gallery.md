# ADR-0007 — Explicit archive gallery capability

Status: accepted for the first P7 slice.

An optional gallery can declare a data-only block and request archive.gallery. It never receives database handles, account credentials, provider URLs, or implicit media access. The shell renders its declared controls. Core chooses the Chicago interval, ranks allowed archive rows before pagination and rechecks active app, Safe Mode and global ratings for mediated media. This capability is available to independent packages under the same approval flow.

Popular preserves casefolded creator groups, total nonnegative reactions and stable ordering. The cover is the most-reacted work, then newest, then largest numeric ID. Creator ties use newest work and normalized name. Unavailable and unclassified rows remain in the archive but do not contribute visible data. Coverage is tracked separately from availability and is measured against the enabled ratings. Existing metadata time and rating indexes support bounded calendar ranges without a new database or repeated Civitai fetches.

Image cover requests use their own low-byte budget, but share the two-request relay ceiling and may occupy at most one slot globally. The shell only requests intersecting covers and abandons queued covers on page changes. No video is loaded as an image cover and no untrusted URL is handed to the shell.
