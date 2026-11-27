# ADR-0037 — Separate the creator-size marker from the artwork explanation

Status: accepted with local browser, pinned v3 and isolated provider evidence. See the phase ledger for validation.

The pinned v3 browser can show both a model-backed artwork recommendation and a separate Emerging marker for a creator with fewer than 1,000 followers. The artwork label describes why the selected item ranked. The creator marker describes a verified follower observation. Combined labels would incorrectly imply a match on unscored artwork or leave the old explanation on a different carousel item.

Core attaches an optional, exact creator-size flag to the existing scoped decoration response. The shared artwork card renders it beside the count so it is distinguishable from the artwork label. The compact card uses a labeled inline mark instead of adding a row that would overlap the artwork label. Cached counts describe their last observation. Unknown counts and the exact 1,000 boundary do not qualify. A stale decoration does not make a creator eligible for the Emerging ranking. Existing reaction and follow authorities do not change.

Replay all four labels and the unknown case on the same named pinned archive. Confirm both badges can appear on the same card, that the artwork explanation disappears when the carousel changes, and that the creator marker remains a separate piece of metadata. Review desktop and tablet builds under the approved shell visual gate.
