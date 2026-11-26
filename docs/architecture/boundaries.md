# Dependency boundaries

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
