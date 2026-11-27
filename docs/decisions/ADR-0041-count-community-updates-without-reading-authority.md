# ADR-0041 — Count Community updates without changing reading authority

Status: accepted for local browser and broker behavior. Hosted operation remains deferred.

Pinned v3 checks for visible, new or newly available recommendations without replacing the current cards or moving the user. The v4 broker's normal page read establishes an expiring presentation and media/action authority. Reusing that foreground operation in a background timer would silently change the approved page while the reader is using it.

Use a GET-only notice on the existing broker. It revalidates the reader, first-party app approval, current rating rules, and local content and media policy. It compares at most four canonical eight-row feed pages against the current server-owned presentation and returns counts only. A capped count is a lower bound. It neither changes loaded cursors nor grants media or contribution access. A stale, malformed or failed read does not replace the deck or notice. An explicit access denial clears the view. A separate probe lock avoids blocking a user-initiated foreground refresh.

The shell schedules probes at one-minute intervals while the Community surface is visible. Filter change, refresh, view departure and document hiding cancel the old result. The nonmodal notice does not reflow the deck or move scrolling. Explicit Refresh to show reads a normal new presentation and scrolls to the top. Preserving loaded pages across a later re-entry belongs to the separately tracked M01 path. Hosted operational approval remains under M07.
