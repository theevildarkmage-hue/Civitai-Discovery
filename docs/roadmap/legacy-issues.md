# Legacy issue dispositions

Source: public GitHub API, checked 2026-11-26. All listed issues and PRs were open and neither PR was merged. Current dispositions apply only to Discovery 4.0.

| Reference | Disposition | Reason / evidence needed |
|---|---|---|
| [PR 63](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/pull/63) | Accepted goal, not patch | R02/R15 require Docker. Use packaging and deployment ideas as reference, independently validate custody, TLS and persistence. |
| [PR 22](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/pull/22) | Deferred | Collection Analytics is an optional candidate, not launch parity. |
| [18](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/18) | Deferred | Filtered placeholders are an open design proposal and could disclose filtered counts. |
| [23](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/23) | Deferred | Notification Insights is explicitly optional and the proposal is on hold. |
| [28](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/28) | Deferred | Age can require extra upstream lookups and is not shipped parity. |
| [30](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/30) | Deferred | Preserve shipped frequent-poster behavior, not the proposed adjustable control. |
| [31](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/31) | Deferred | Public comments are a separate side effect and not an approved recommendation requirement. |
| [37](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/37) | Superseded by stricter gate | P2/P3 explicit TLS LAN, host and origin enforcement, browser-specific authenticated sessions. |
| [38](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/38) | Accepted hardening | P3 least-privilege definer ownership and direct-policy checks in disposable Postgres. |
| [39](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/39) | Accepted hardening | P3 device/session lifecycle and bounded retention compatible with existing identities. |
| [40](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/40) | Accepted parity and hardening | P3 serialized rotation and recovery, no stale session overwrite or action replay. |
| [41](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/41) | Accepted documentation | P3 distinguish local OAuth outages from Supabase eligibility and enforce online authorization remotely. |
| [42](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/42) | Accepted measurement | P4/P9 bound thumbnail/cache resources, do not make a media archive. |
| [43](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/43) | Accepted measurement | P4/P9 benchmark actual indexes, counts and query plans before optimizing. |
| [44](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/44) | Accepted hardening | P1/P9 lockfiles, integrity and dependency maintenance. |
| [45](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/45) | Superseded by fresh docs | Start with phase ledger and matching operational and packaging guides. |
| [46](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/46) | Accepted hardening | P6 validate GitHub asset origin and redirect targets as part of package trust. |
| [47](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/47) | Accepted hardening | P7 server-side owner quota and replay-safe withdrawal semantics. |
| [48](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/issues/48) | Decision deferred to P6/P9 | Pin reviewed digests now in design, evaluate independent signing and trust roots before claiming signed updates. |
