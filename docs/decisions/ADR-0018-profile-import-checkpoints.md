# ADR-0018: Resumable profile imports

- Status: Accepted
- Scope: P02

The pinned v3 sync saves a cursor after each page, never retires the last good snapshot before it reaches the end, and requires 24-hour freshness and at least a minute between automatic attempts. Preserve those guarantees in core. Follow and reaction data still feed the existing social snapshot contract used by gallery ranking and creator history.

An explicit My Profile action starts an import. Store validated reaction pages and their resume cursors in a private, bounded local SQLite journal. The journal has a 24-hour age limit, a 500-page cap, and no grants, media, prompts, or unrelated provider fields. Replaying a valid journal does not call the provider again for completed pages. An attempted page that is interrupted or rejected is never checkpointed. A complete run verifies its owner and scope, rejects suspicious shrinkage, and atomically replaces the previous snapshot. The UI distinguishes interim unique-work counts from committed activity.

Automatic refresh is off until enabled. Consent is bound to the active owner and My Profile package approval, survives a restart, and is required before the idle core scheduler can read Civitai. The scheduler rechecks the account and module between requests. It does not start when the profile approval is inactive or local authentication cannot be established. Stop leaves committed pages available for manual resume and turns automatic refresh off. Deleting local discovery data also forgets the owner's checkpoint and consent.

The larger optional creative analysis remains a distinct user action. It uses separately paced samples and resumes from completed normalized phases within one installation process. Do not persist those intermediate tag/model samples on disk or automatically collect them under activity-refresh consent. Enabling automatic activity refresh authorizes follows and reactions only. Keep the SDK and module bindings free of journals, account identifiers and scheduling authority.

The built-browser replay compares saved and interim counts, stops a held second page, reloads, switches fixture owner, resumes from the exact cursor, and stops and resumes creative analysis. The integration replay covers a process restart, cross-owner and replacement-approval negatives, the retry window and no provider reads merely to check schedule consent.
