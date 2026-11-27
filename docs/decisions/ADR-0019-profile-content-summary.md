# ADR-0019: Shared account content summary

- Status: Accepted
- Scope: P06

The pinned v3 My Profile summary distinguished a never-imported state from confirmed empty preferences, surfaced category counts beside a direct management link and refreshed the local gallery after a successful read. V4 preserves these outcomes in one account-content summary controller shared by Settings and My Profile. My Profile exposes the fixed Civitai account link and a read-only refresh, not duplicate editing switches.

Core computes counts from normalized rules, returns them only for the current owner and rechecks the authenticated session during refresh. Aggregate artwork counts include known and unknown sources without double counting a work. The DTO never contains the hidden names, IDs, or raw provider result. Aged or failed evidence is shown explicitly and does not lift an existing restriction. Local category switches remain separate from the upstream controls. Publication sends one local content-change notification and relies on the same broker policy used for delivery, even if the user has moved to Daily Gallery.

The SDK only receives the host's existing protected read/refresh adapter. It provides consistent status and cooldown handling and uses normal navigation, without passing Discovery credentials or a referrer to the provider account page. Live provider status and hosted acceptance are outside this fixture replay.
