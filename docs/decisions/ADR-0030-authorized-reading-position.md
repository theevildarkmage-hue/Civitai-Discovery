# ADR-0030 — Revalidate a saved reading position before restoring it

Status: adopted for D15.

v3 parked the scroll of each top-level view. On reload it fetched saved gallery pages before scrolling and skipped that restoration if the order was no longer reliable. It suspended its seen observer while moving the viewport. Reusing a raw pixel without reconstructing the same content can take a reader to another artwork and treat the move as an encounter.

The shell saves per-app positions in the current browser tab. The server supplies an opaque browser preference namespace for the authenticated account. It does not convey access. The shell saves viewport dimensions and card size, a compact ordered ID comparison, and bounded local selection data. It saves no gallery ticket, credentials, media URL, raw history records or provider result. Sign-out and a changed signed-in account retire the old namespace. No position is synchronized off the installation.

Daily reconstructs the previously mounted range using a freshly authorized gallery read and a new reading order. It uses one core read at a time and abandons the optional reconstruction if the view changes or the local four-second re-entry budget expires. It does not issue provider requests to fill a scroll position. Time Machine rechecks each local cursor within the current authorized creator projection and restores only after it has mounted the correct walk or creator-history window and its controls. A different scope, ranking or viewport returns to the start rather than interpreting a stale pixel. At the document bottom the browser clamps to the current scrollable range.

The shared SDK owns ordered-layout comparison and viewport movement. Modules configure which local view to open, and their domain workflows still go through core. Restoring by programmatic scroll does not record a viewing encounter or ask to continue the archive automatically. A held prior request cannot contribute cards to a new selection. No user data is migrated by this feature.
