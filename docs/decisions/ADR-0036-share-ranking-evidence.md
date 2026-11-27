# ADR-0036 — Share ranking evidence without module dependencies

Status: accepted. The Foundation Preview ledger records the application gate.

Pinned v3 weights reactions over saved historical positives, counts tags and model versions in uploaded work, and compares both signals with a population sample that accumulates distinct artwork over time. Scoring only the most recent three result pages loses older but still meaningful signals. Requesting separate histories for Daily Gallery and My Profile doubles provider activity and can give the two applications different answers.

Core keeps one owner- and rating-scoped reacted-work index and one uploaded-work index. Both workflows use their existing bounded collectors and admit each commit only while the activity is permitted. They share one collector lock per index, so one workflow cannot race another on the same cursor. Each can populate these indexes without the other module being enabled. Ranking reads aggregates and never sends raw private activity to the shell. The gallery's history aggregate also matches the activity generation. Partial populations do not become full coverage or erase an earlier verified result.

Store a bounded comparison sample with artwork deduplication and normalized tag counts. Collect up to ten pages of 100 works for a new activity generation through the same paced transport, rather than refreshing during every tag continuation. An interrupted batch does not advance the comparison receipt. A reversible service error may reuse a previous owner- and rating-matched sample as partial evidence. A revoked owner or displaced request may not save or expose late results. Rank explanation continues to describe only the displayed eligible artwork.

Reusing complete uploaded-work data does not prove later activity is detected automatically. The Profile refresh and activity scheduling remain separate behaviors. Acceptable evidence for this batch includes larger than 150 records, a fresh gallery without My Profile, a saved gallery without redundant history requests, exact older evidence and model share, prevention of cross-owner reads, and existing Profile regressions.
