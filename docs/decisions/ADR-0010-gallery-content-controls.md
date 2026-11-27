# ADR-0010 — Shared presentation gate for Civitai content controls

Status: locally verified with protocol fixtures.

Keep the account mirror, tag evidence and shared archive separate. The verified owner explicitly imports the full controls from Civitai. Legacy and compact v2 shapes keep explicit, tagged and unclassified exclusions distinct. Replace a snapshot only after a complete, validated read. Unknown versions, malformed data or provider denial never clear known rules. A corrupt existing mirror fails closed. A new installation has no account rules until the owner chooses to import them.

Use three independent persistent local switches. Pausing them leaves the mirror intact and never writes to Civitai. Unclassified implicit exclusions and tag-based rating restrictions above the allowed ceiling cannot be relaxed through these switches. Data and media stay subject to the chosen global ratings.

The same gate is applied before model label choices, counts, ranking, representative selection, carousels, archive previews and upstream media. When hidden tags are active, a missing or expired tag response is not known empty. Check eligible artworks in bounded owner-requested batches, skip denied artwork temporarily without permitting it, and refresh tag evidence after 24 hours or a new controls import. A change to account filter generation invalidates prepared recommendations. Current media policy is checked again after relay. Browser settings changes notify other same-origin tabs and close an old artwork dialog.

The model filter uses canonical archived labels and applies before ranking and carousel admission. The shell can select up to eight archived model labels and combines them as alternatives. The canonical selection is part of the recommendation window and is sent to artwork and media routes. There was no real-account read and no Supabase change during fixture validation. [Civitai controls router](https://github.com/civitai/civitai/blob/main/src/server/routers/hidden-preferences.router.ts) · [Civitai compact wire specification](https://github.com/civitai/civitai/blob/main/src/shared/hidden-preferences/compact.ts)

## Details can restrict a previously admitted work

When verified Civitai details report an exact artwork rating outside the configured set, store that classification as bounded, owner-scoped restriction evidence. Never widen the archived item's eligibility based on this evidence. Applying or pausing account, image, or tag filters does not bypass the separate rating gate. The existing presentation scope must admit the artwork and still identify the same creator and authenticated owner before any evidence is accepted. Reject unrelated IDs and skip optional tag queries once a rating excludes the work.

The shared viewer keeps a plain explanation open without the old media, links, actions, or details. The shared card reconciles the affected slot without discarding other cards. Daily Gallery can query the same creator and selected window for a newly eligible work at the same position, or its last remaining work. This path does not accept the rejected artwork as an anchor. Time Machine and Community remove the excluded individual artwork in place. This does not record a view, change a historical cursor, or submit a moderation action. On close, the SDK restores the affected card, a neighboring card, or an appropriate stable control.
