# ADR-0047 · Publish Profile activity by generation

Status: accepted for the local Foundation Preview candidate. Overall acceptance remains open.

## Context

The pinned v3 importer incrementally persisted reaction pages and resumed after a provider interruption. Replaying an interruption at cursor 50,000 produced 50,001 completed works. The earlier v4 path stopped at 500 pages and assembled the entire reaction history before publishing. Raising that limit alone would increase memory and rewrite costs without addressing progress, crash recovery or reader consistency.

## Decision

- Core owns a private SQLite staging generation and an independently readable completed generation. Each accepted page moves its cursor and normalized rows in one transaction. At successful completion core publishes the reaction mix, creator aggregates and verified following together. A failed or canceled scan does not change the completed generation.
- The staging receipt binds the owner and authorization scope. Core verifies current authority around provider reads, bounds work and network time, and rejects stale publication receipts. Old owner-matched v4 page journals can be adopted transactionally without extending their expiry. Existing completed JSON remains readable until replacement or explicit deletion.
- Gallery and recommendation readers query the relevant creator IDs and unambiguous aliases in bounded groups. Profile reads ranked creator projections from the same core service. Neither the SDK nor individual modules own persistence, credentials or a second interpretation of the same history. A retired Gallery generation uses the existing outdated-page recovery path.
- The visible Gallery can recheck an unconfirmed import acknowledgement or transient progress read without replaying the import itself. The read is scoped to the active Gallery selection, retired on a change, and retried at most twice after a consecutive failure. A completed generation causes a normal fresh Gallery read and does not grant new provider authority.
- The existing all-time behavior is preserved beyond the former 500-page cap. A separate 10,000-page operational guard and existing input validation remain in force. No provider API, content policy or approval scope is widened.

## Evidence and tradeoffs

The isolated Playwright batch `run-3n5ylgs9` passed 19 cases. Desktop dark and tablet light preserved the previously published activity through the outage and displayed 50,001 works only after reopening the same installation and resuming cursor 50,000. The displayed mix was 49,999 Hearts, one Laugh and one Dislike. Captures are under the isolated worktree's `artifacts/foundation/large-profile-scan`. Storage checks in `run-d7f8kriw` passed 21 cases, including publication preservation after provider errors, account scope, cancellation, cursor recovery and absence of token material from the persisted SQLite files. Tests use isolated provider responses, not a live account.

This adds a private schema and a one-time compatibility bridge, but bounds write size and avoids caching a history-sized list. The main composite gate is tracked separately in the Foundation Preview ledger.
