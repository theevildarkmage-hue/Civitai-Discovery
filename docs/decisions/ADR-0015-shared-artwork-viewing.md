# ADR-0015 — Shared artwork and viewing history

Daily Gallery, Time Machine, Community and generic archive blocks render the same artwork component. The shell injects authorized API callbacks. Creator- and artwork-led layout, artist actions, and local presentation policy are optional component inputs. Feature packaging remains declarative and independent. A module cannot add trusted code by declaring a block or importing SDK types.

Core owns the canonical owner/creator and owner/artwork records. It adds those tables in the existing gallery history database, keeping the dated creator projection consumed by ranking. Reusing the existing file avoids a database copy or second authority during migration. A creator-only record from v1 becomes a creator record, never a fabricated work view. Time Machine's traversal cursor stays purpose-specific and monotonic. A record from another surface informs presentation, not cursor advancement.

Only IDs the active module can already view may be recorded or annotated. UI observation requires exposure, dwell, trusted downward input and complete departure above the viewport. A carousel move invalidates prior dwell. Core returns the accepted subset rather than inviting optimistic history. An eligibility change during media delivery remains subject to the existing recheck. SDK validators are not a security boundary.

The core history tables do not use hosted services. The automatic display preference, page-exit flush, full card control parity and v3 ranking equivalence are separate acceptance items in the behavior register. See [the layer ownership matrix](../CORE_MODULE_BOUNDARIES.md).

## Creator card enrichment

Use the legacy fixed Civitai creator and artwork reads behind a bounded core broker rather than adding calls to each card or shipping credentials to the SDK. A bad or unavailable observation must not exclude an otherwise eligible card. Cache the validated creator metadata locally in process, distinguish a stale count from zero, and authorize the first-party avatar relay separately. Keep reaction selections out of the creator cache. The trusted host supplies only the permitted projection, and the SDK reconciles it against the selected work and any newer explicit action. Prepared recommendation reasons are a separate projection of the exact ranked artwork and must not be inherited by a carousel neighbor.

Store the show, dim or hide display choice in a per-module browser-origin key. This is an installation UI preference for that browser, not an authority or a copy of account activity. The SDK falls back to the default if storage is unavailable or an enum value does not apply to the module. Core viewing history and content decisions remain unchanged.

For tab return, keep the Daily Gallery location in the current shell only. Re-read the scoped result rather than keeping detached card DOM or expired media URLs. Apply the saved scroll only after the result window, approved order and generation match. Capture before focus moves to a neighboring view, and leave viewed history unchanged when restoring a position.
