# ADR-0043 — Revalidate Community positions on return

Status: accepted for local browser and broker behavior.

Pinned v3 keeps pages and scroll across view switches while reconfirming Community access. Restoring a DOM card or earlier server result before that check would give stale content or controls a second life.

Store only an in-memory, owner-bound reading bookmark in the trusted shell. It holds a presentation comparison key, loaded-page count, selected media type, displayed carousel positions and the common SDK viewport position. It expires with the browser document. Core checks the resume key against that owner's current app approval, policy, exact active presentation and original deadline. The retained state includes original validated credit and time. The broker reconfirms current membership and quota, reapplies eligibility and never refreshes an existing media, mutation or cursor grant on a resume.

When a receipt is replaced or expired, ordinary foreground reads reconstruct at most the existing six-page deck using only newly approved cursors. Apply the previous carousel selections and pixel position only if the resulting layout and viewport match. Restore scrolling after the whole view is mounted. An inaccessible member sees no old cards, an unavailable service can be retried, and retiring the view makes existing controls inert and aborts its list and notice reads.

This is local parity and verified outage handling. The scoped broker does not change hosted authorization, enrollment or any deployed services.
