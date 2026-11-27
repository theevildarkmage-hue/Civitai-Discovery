# ADR-0025: Public archive evidence and local hash statistics

- Status: Accepted
- Scope: D07

Keep the public Civitai listing as the capture source. Normalize only supported maturity values, media kinds, first-party preview URLs, bounded counters, and unambiguous model names. Explicitly conflicting creator IDs or ratings do not gain eligibility. Old public evidence survives an incomplete listing only when the stored source, creator, media type and rating still match. A verified provenance or rating change does not inherit old values. Video still hints continue to use the already approved relay and bounded owner cache.

Reuse the authorized, grouped `image.get` replies for visible Daily Gallery artwork. Check identity, public availability, maturity and current archive binding before storing public counts, hash, or canonical model label. A changed scope, stale reply, missing entry or partial reaction total must not replace a current score. No new provider traffic, offscreen sweep, personal reactions, prompt content, or timestamps from a different archive sort is saved by this path. Detail requests still revalidate current eligibility and may read generation and tag details on demand. The legacy archive had a standalone sweep helper but no automatic user-facing offscreen sweep in this version. v4 keeps the existing smaller visible-deck bound and avoids extra provider reads.

Preserve the legacy duplicate diagnostic as a local Storage report. The legacy browser comparison uses the actual pinned API because v3 had no equivalent built-in control. Compare only saved hash and dimensions, and distinguish missing hash coverage from a confirmed zero match. Archive reads always apply the current rating and content policy. The report yields only aggregate counts and does not fetch, decode, hide or delete media. A bounded SQLite deadline returns an error and invites a narrower period instead of publishing an incomplete count.
