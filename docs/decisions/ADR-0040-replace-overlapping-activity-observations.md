# ADR-0040 — Replace overlapping activity observations

Status: accepted for bounded local reconciliation. Broader historical coverage remains open in parity R03.

Pinned v3 replaces a work's reaction types when the same work is observed again. The previous v4 collector and tag membership index merged old and new types. When a later page changed Heart to Dislike, the aggregate still showed a Heart and left the work eligible for positive affinity.

Core keeps the last complete authorized reaction observation for a given artwork in the scan. A conflicting creator ID is invalid. A repeated row is not a second work, and a known tag set remains useful when the later response contains no tags. The shared owner-bound page journal, cursor checks and final publish rule remain unchanged. Derive the reaction mix and positive affinity from reconciled rows rather than carrying them across an incomplete refresh. My Profile's existing opt-in schedules the same core job. Daily Gallery and My Profile do not duplicate this logic.

The pinned `TasteStore._store_page` replay and the built browser agreed on Dislike, Like and Laugh after an overlapping page. Opted-in refresh in the desktop and tablet browser kept the prior complete snapshot when page two failed, requested only the saved cursor next, then applied the new follows and exact final reaction mix. One logged page failure does not silently delete activity or let another owner read it. `test_activity_reconciliation_browser.py` and the focused regression gate cover these outcomes. The 500-page/50,000-work budget is reported separately from source-level proof of a user's entire history.
