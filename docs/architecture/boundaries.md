# Dependency boundaries

[CORE_MODULE_BOUNDARIES.md](../CORE_MODULE_BOUNDARIES.md) is the binding three-layer contract and ownership index. This document retains the earlier implementation notes.

```mermaid
flowchart LR
  Browser --> Shell[Web shell]
  Shell -->|HTTP contract| Core[Trusted local server]
  Shell --> Contracts[Public contracts]
  Core --> Contracts
  Module[Optional module] --> SDK
  SDK --> Contracts
  SDK -. mediated operation .-> Core
  Core -. later phases .-> Data[(SQLite)]
  Core -. later phases .-> Provider[Civitai and Supabase]
```

P1 build serves only fingerprinted shell assets, index and health JSON. No optional code runs on the server. Shared schemas do not have an upward dependency. Modules, when implemented, may only depend on public SDK/contracts and local assets. A separate browser runtime and permission broker are phase 5 gates.

P7 Gallery adds an explicit archive.gallery permission to the existing registry and broker. Only trusted core ranks or navigates local archive rows, and the shell consumes bounded cards and same-origin media. Official packages use the install and consent path available to independent packages. See ADR-0007.

Time Machine and My Profile use independent typed packages. Time Machine shares archive policy and media brokerage without depending on an installed Gallery. My Profile uses core-owned social snapshots and returns only owner-scoped summaries or bounded analytics. Private capability reads and explicit provider actions use separate approval. See ADR-0011 through ADR-0013.
