# ADR-0010 — Shared presentation gate for Civitai content controls

Status: locally verified with protocol fixtures.

Keep the account mirror, tag evidence and shared archive separate. The verified owner explicitly imports the full controls from Civitai. Legacy and compact v2 shapes keep explicit, tagged and unclassified exclusions distinct. Replace a snapshot only after a complete, validated read. Unknown versions, malformed data or provider denial never clear known rules. A corrupt existing mirror fails closed. A new installation has no account rules until the owner chooses to import them.

Use three independent persistent local switches. Pausing them leaves the mirror intact and never writes to Civitai. Unclassified implicit exclusions and tag-based rating restrictions above the allowed ceiling cannot be relaxed through these switches. Data and media stay subject to the chosen global ratings.

The same gate is applied before model label choices, counts, ranking, representative selection, carousels, archive previews and upstream media. When hidden tags are active, a missing or expired tag response is not known empty. Check eligible artworks in bounded owner-requested batches, skip denied artwork temporarily without permitting it, and refresh tag evidence after 24 hours or a new controls import. A change to account filter generation invalidates prepared recommendations. Current media policy is checked again after relay. Browser settings changes notify other same-origin tabs and close an old artwork dialog.

The model filter uses canonical archived labels and applies before ranking and carousel admission. The shell can select up to eight archived model labels and combines them as alternatives. The canonical selection is part of the recommendation window and is sent to artwork and media routes. There was no real-account read and no Supabase change during fixture validation. [Civitai controls router](https://github.com/civitai/civitai/blob/main/src/server/routers/hidden-preferences.router.ts) · [Civitai compact wire specification](https://github.com/civitai/civitai/blob/main/src/shared/hidden-preferences/compact.ts)
