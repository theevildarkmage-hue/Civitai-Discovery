# ADR-0021: Distinct reacted-work tag history

- Status: Accepted
- Scope: P01

The pinned v3 dashboard counts tags against distinct reacted works, not reaction records or the latest page. It remembers previously observed tags and enriches only new artwork on an incremental sync. Use those distinct-work denominators and the legacy distinctive-tag support floor. Keep the recent reaction sample separate from full tag coverage and from the complete activity reaction mix.

Explicit profile analysis may maintain a private, owner- and rating-scoped tag index. Provider work IDs are used locally to deduplicate membership and reuse known labels. Do not retain prompts, raw listing payloads, source links or credentials. Core commits each page and its opaque cursor together, revalidates authority before writes, rejects repeated cursors and suspiciously shrunken snapshots, and caps network and storage use. Confirmed empty tag arrays are complete metadata. An unavailable or malformed tag response stays unavailable and never manufactures an empty observation.

A completed membership scan can subsequently retry only unresolved metadata. A later activity generation revalidates membership without requesting the known tag lists again. A new owner never receives the previous owner's index, and deletion of local discovery data removes the associated tag facts. The automatic activity refresh consent does not authorize this collection.

The pinned and built applications share a 205-work fixture. They agree on the five-work, 2.4% tag and its 2.4 times representation in the comparison sample. The built browser also tests a real restart of the analysis service, page overlap, an unavailable and then confirmed-empty tag response, recovery at the saved cursor and a later one-artwork enrichment batch.

Keep the primary activity control mounted across unrelated profile progress and preference projections, as the pinned v3 import button does. Replacing the control mid-press discards the browser click and leaves the prior generation visible even when the backend is healthy. Replace the control when its actual command changes from import to stop or back. The tablet regression delivers a core preference update between pointerdown and pointerup and requires exactly one refresh request and the new 206-work projection. No operation is automatically replayed.
