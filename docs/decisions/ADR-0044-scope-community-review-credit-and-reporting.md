# ADR-0044 — Scope Community review, credit and reporting

Status: local browser behavior verified. Deployed policy remains under M07.

Community owns its recommendation draft, selected credit and report workflow. The shared SDK owns preview playback and loaded-state detection, the artwork card, and safe attribution rendering. Core owns verified media admission, immutable intent identity, current app/owner/policy and the established backend operations.

A visible recommendation requires decoded image or video data before the user can submit. Changing a draft retires its response and preview, then starts only a debounced read. Rating-hidden previews return no author, rating label, thumbnail or video. Where the provider supplies no artwork title, the visible confirmation labels the verified Civitai record by type and ID. A transport ambiguity is only eligible for explicit retry of the same unexpired intent with its original idempotency key. No read or callback can automatically write.

Work-specific credit is rendered as plain text plus a fixed-origin, encoded Civitai profile link in the shared card and detail surface. Decorative links are siblings of the artwork action rather than nested controls. New card selections repaint the appropriate credit. If current policy excludes the selected artwork, remove its credit with its media and controls. V4 uses the same public Civitai profile origin as its other outbound links.

Reports retain the exact reason through a temporary busy response and need another explicit click. A confirmed response cannot be repeated from the same surface. The backend's owner/artwork deduplication is authoritative across visits. A report does not replace the list or use recommendation quota. Deployed moderation, authorization and backend limits remain hosted M07 acceptance.
