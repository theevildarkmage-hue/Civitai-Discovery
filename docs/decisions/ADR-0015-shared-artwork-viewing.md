# ADR-0015 — Shared artwork and viewing history

Daily Gallery, Time Machine, Community and generic archive blocks render the same artwork component. The shell injects authorized API callbacks. Creator- and artwork-led layout, artist actions, and local presentation policy are optional component inputs. Feature packaging remains declarative and independent. A module cannot add trusted code by declaring a block or importing SDK types.

Core owns the canonical owner/creator and owner/artwork records. It adds those tables in the existing gallery history database, keeping the dated creator projection consumed by ranking. Reusing the existing file avoids a database copy or second authority during migration. A creator-only record from v1 becomes a creator record, never a fabricated work view. Time Machine's traversal cursor stays purpose-specific and monotonic. A record from another surface informs presentation, not cursor advancement.

Only IDs the active module can already view may be recorded or annotated. UI observation requires exposure, dwell, trusted downward input and complete departure above the viewport. A carousel move invalidates prior dwell. Core returns the accepted subset rather than inviting optimistic history. An eligibility change during media delivery remains subject to the existing recheck. SDK validators are not a security boundary.

The core history tables do not use hosted services. The automatic display preference, page-exit flush, full card control parity and v3 ranking equivalence are separate acceptance items in the behavior register. See [the layer ownership matrix](../CORE_MODULE_BOUNDARIES.md).
