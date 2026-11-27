# ADR-0017: Owner-bound local discovery reset

- Status: Accepted
- Scope: P05

The pinned v3 reset deletes imported reactions, follows, derived taste and follower observations, and synchronization data. It neither signs the user out nor deletes archived galleries or viewing progress. v4 preserves this distinction. A module uninstall is not a substitute for clearing account-derived data.

Use a trusted, same-origin shell action with an explicit confirmation and the current authenticated owner. Modules cannot select an owner or acquire deletion authority through profile-read permissions. The shared SDK owns confirmation, cancellation and focus. The trusted My Profile adapter owns the copy and refreshes affected views after verified success.

Core cancels the owner's affected work and fences publication with the same locks used to save completed results. Delete the owner's verified local activity snapshot and follower observations. Retire in-memory recommendation and analysis results. Do not change credentials, Civitai data, content policy, the shared archive, previously seen works, or Time Machine checkpoints. A subsequent import is a separate user action. An unconfirmed deletion is never retried automatically or shown as a success.

In integration tests, a held response cannot restore removed data. In the built browser, cancelling sends no request and confirmation clears the owner's summary while the other owner, Daily Gallery and Time Machine progress remain intact. Another import is available without signing in again.
