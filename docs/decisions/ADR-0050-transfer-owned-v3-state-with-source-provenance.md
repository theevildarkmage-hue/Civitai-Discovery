# ADR-0050 · Transfer only v3 state with provable ownership

Status: accepted for the local migration candidate.

The v3 archive keeps shared artwork and collection coverage separate from account state. Its `taste.sqlite3` binds the current snapshot to `sync_state.account_id`. Its first gallery observer could incorrectly mark creators seen when a view changed, and v3.0.2 accepts only later `tracking_version=2` records. Its Time Machine tables, in contrast, store usernames, opaque cursor and positions without an account key. Reusing those positions could surface another account's activity after a provider switch or against the wrong content policy.

The trusted loopback launcher may select a separate `--legacy-profile` root. Core reads an existing SQLite snapshot without creating source sidecars and checks current verified owner, time-bounded preview ticket and source fingerprint. Storage exposes only scoped counts and explicit confirmation. The destination uses its existing core stores and preserves newer observations. No source location, provider token, fixture identity, trusted endpoint, LAN flag, legacy cursor or credential is copied. Module packages have no migration capability.

- Shared artwork and coverage stay with the existing separate archive importer.
- Creator visits enter the shared owner-scoped viewing store in one transaction. Old observer rows and invalid records are counted but not copied. A creator visit never invents a viewed artwork.
- Preferences are allowlisted and applied atomically through the current settings revision. The old default does not enable autonomous collection unless the current owner gives explicit consent. Already imported preferences do not overwrite newer choices on retry.
- Historic follower counts can fill missing local rows for display, always stale and without granting name-to-ID authority or ranking freshness. Existing observations are never overwritten. A legacy exclusion can seed a restrictive, stale mirror only when no destination policy exists. Imported hidden artwork remains restricted until a current provider read verifies the applicable rule.
- Provider-authoritative follows and derived taste caches are rebuilt from the verified owner's current profile. The legacy Time Machine database contains no reliable owner key, so it is not attached or queried for position during migration. Existing v4 positions are preserved and new walks are rebuilt under fresh ownership and content policy. The dry run identifies these exceptions. All original source files remain unchanged and available in v3.

The local browser replay checks preview without writes, cancel, owner switch, confirmation, supported preferences, stale-only imports and preserved archive data on desktop and tablet. Repeated and interrupted transfers are additionally covered directly against the exact source schema. See [local Storage](../operations/storage.md).
