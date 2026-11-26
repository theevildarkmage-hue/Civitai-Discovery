# Requirements traceability

Design links are not acceptance evidence. A dash means the implementation or regression is not yet available.

| ID | Short requirement | Phase | Implementation / design | Test or evidence | Status |
|---|---|---|---|---|---|
| R01 | Plugin-first platform; GitHub URL installs and curated store; official and community modules use same SDK. | 5–6 | Module schema and broker | P5 checkpoint tests; remaining gates pending | IN_PROGRESS |
| R02 | Browser-first, localhost and internal network access, Docker; responsive tablet support. | 2,3,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R03 | Single Civitai account per installation; mandatory OAuth; verified Supabase enrollment; no Civitai tokens in online DB. | 3 | core identity, vault and Edge transport | P3: live UserInfo, fixtures, isolated SQL; hosted Edge deferred | LIVE SUPABASE DEFERRED |
| R04 | Open independent modules; reviewed store pins specific releases; restrict arbitrary backend/system execution. | 5–6 | Module schema and broker | P5 checkpoint tests; remaining gates pending | IN_PROGRESS |
| R05 | Civitai capabilities, local data, jobs and approved external APIs through SDK; shared online storage owner-approved only. | 4–6 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R06 | Every optional app can be disabled; core auth, filters, network, settings and App Manager remain. | 2,5 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R07 | Hybrid shared SQLite; main DB strongly preferred; module data isolated by access layer. | 4–5 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R08 | Core collects new metadata every configurable 12 or 24 hours; modules reuse it. | 4 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R09 | Strong official design system with custom module UI allowed. | 5 | Module schema and broker | P5 checkpoint tests; remaining gates pending | IN_PROGRESS |
| R10 | Independent core/module updates; manual default, configurable auto-update. | 6,9 | — | — | NOT_STARTED |
| R11 | Stack priorities: maintainability, performance, installation, contributor ease, ecosystem maturity, in that order. | 0 | ADR-0001 | P0 stack comparison | P0 EVIDENCE |
| R12 | AI-first repo, enforced boundaries and regression protection; privacy and documentation gates. | 1 onward | guards / checks workflow | P1 negative controls | P1 EVIDENCE |
| R13 | Clean implementation; dedicated migration of local DB and settings. | 8 | — | — | NOT_STARTED |
| R14 | Parallel development; eventually replace/delete old repo after migration and transition. | 10 | — | — | NOT_STARTED |
| R15 | Self-contained native installation and module packages; no user-installed language runtimes or build tools. | 6,9 | — | — | NOT_STARTED |
| R16 | Lightweight and cross-platform; ARM64 where it does not add complexity. | 0,9 | ADR-0001 | P9 performance and platform gates pending | DESIGN ONLY |
| R17 | Local-only diagnostics; no telemetry or device/log uploads. | 2,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R18 | Strict online Civitai requirement; Supabase outage exception for verified users with retries. | 3 | core identity, vault and Edge transport | P3: live UserInfo, fixtures, isolated SQL; hosted Edge deferred | LIVE SUPABASE DEFERRED |
| R19 | Collect all authorized metadata; global presentation filters. | 4–5 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R20 | Store submissions via Civitai DMs; owner review; hybrid revocation provisional. | 6 | — | — | NOT_STARTED |
| R21 | Monorepo for core and official apps; independent packages; community template. | 1,5–6 | Monorepo and typed external template | P5 independent Node build verified; install in P6 | IN_PROGRESS |
| R22 | Replaceable GUI shell; traditional tabs first. | 2,5 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R23 | Hybrid settings UI; isolated validated namespaces. | 2,5 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R24 | Hybrid safe recovery; Safe Mode; protect data first. | 2,6,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R25 | User-initiated backups only; unlimited retention default, optional cleanup. | 4,8 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R26 | Uninstall preserves module data by default; optional deletion; shared data retained. | 6 | — | — | NOT_STARTED |
| R27 | Research then production development; targeted validation of high-risk components only. | 0 | ADR-0001 / threat model | P0 report and Windows packaged SQLite probe | P0 EVIDENCE |
| R28 | Supabase free-tier resource limits formal design objective; no new central infrastructure without approval. | 0,3,6 | Supabase budget and P3 identity cache | P3 outage tests; staging usage and P6 pending | P3 LOCAL EVIDENCE |
| R29 | Core-mediated communication; no hard optional-module dependencies. | 5 | Module schema and broker | P5 checkpoint tests; remaining gates pending | IN_PROGRESS |
| R30 | Name Civitai Discovery; unofficial companion; separate clean repo. | 1,10 | README and web shell | P1 brand, browser and privacy evidence | P1 EVIDENCE |
