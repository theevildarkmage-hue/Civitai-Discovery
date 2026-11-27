# ADR-0028 — Dated archive collection through the public listing API

Status: adopted for D05.

The v3 collector used bounded offset probes and sliced the browser image index. Both paths sought a date boundary, resumed a saved checkpoint, and rejected suspect page coverage. The current public REST listing supports a dated cursor and the older offset-at-time form. That route enforces provider eligibility. Direct browser-index reads are not equivalent to it.

Core opens the required Chicago half with the dated public listing. If the cursor is rejected or doesn't locate the window, core can try the older form once against the same endpoint. Authorization denial, owner changes, narrowed ratings and rate limits must not trigger fallback. The account scope, pacing and response budget stay the same. The lower-bound witness must match the requested rating. Subsequent cursors are opaque and saved transactionally. Repeats and empty runs cannot silently finish a period.

A retired cursor can be reopened for the same window without deleting artwork. A selected build explains unverified reach and retains the previous gallery. Unattended capture retries an unavailable range after six hours or reopens a retired cursor after 30 minutes. A dated response only proves reach for the requested window and rating. It does not establish a global retention floor. The existing benchmark estimate starts no collection.

Use at least three completed peers from the previous 14 days, from the same Chicago half and rating, to check for a severe volume drop. As in v3, a peer median of at least 1,000 and a target under 20 percent defers completion. Unlike v3, compare each rated feed so a more active rating can't invalidate a different cohort. Rebuilds compare with peers from the working archive without replacing the previous gallery while waiting.

Limited anonymous safe-rated public reads on 27 November 2026 returned records just before the selected boundaries in November 2026, November 2024, and July 2023. The older cursor returned records at the requested instant, which the writer excludes from the earlier half. That evidence does not verify an entire live collection, authenticated ratings, or provider retention.

See the [public listing handler](https://github.com/civitai/civitai/blob/main/src/pages/api/v1/images/index.ts), [provider listing routing](https://github.com/civitai/civitai/blob/main/src/server/services/image-search.service.ts), and [current cursor format](https://github.com/civitai/civitai/blob/main/src/server/common/feed-cursor.ts).
