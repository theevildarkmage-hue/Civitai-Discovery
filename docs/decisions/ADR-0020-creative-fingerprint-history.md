# ADR-0020: Scoped creative fingerprint history

- Status: Accepted
- Scope: P03 and the profile dashboard portions of P01

The pinned v3 fingerprint reads a historical public listing once, stores normalized upload facts, and stops later refreshes at the first page with a previously saved artwork. Its tag strength uses distinct work IDs, a 10% recurrence floor and a 1.5 times baseline criterion. Preserve those mechanics rather than substituting a recent-only sample.

Keep the owner, rating scope and resume cursor in core's private upload store. A normalized page and its cursor are committed together. Missing metadata and interrupted pages cannot silently become a completed history. The store has request, artwork, SQLite page and distinct-signal bounds. Disclose scope and incomplete coverage in the app. Retain the most recent validated analysis report for the same owner, known activity generation, package approval and content rules, including across a core restart. Reset removes that owner's corpus and reports.

Model frequencies use distinct saved works. Core reads at most eight missing public model labels per analysis, over the fixed Civitai route without OAuth credentials. It checks the returned version before caching the normalized label. Missing or deleted model metadata retains a version-ID fallback and does not fail the fingerprint.

Keep descriptive reaction counts separate from positive follow affinity, as defined by ADR-0013. A confirmed profile follow updates both displayed metrics and the owner's saved following set. If an import had already captured its follows, merge the confirmed newer follow states before committing. Never use an uncertain result to change the local total.

The pinned v3 and built v4 tests use the same 15-upload fixture and 100-work comparison corpus. They verify the same 6.7 times distinctive signal and 8/15 and 7/15 model shares. Built v4 browser tests also exercise an interrupted second page, process-independent rehydration, a missing label, and a one-page update that adds two uploads.
