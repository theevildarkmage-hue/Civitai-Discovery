# Requirements traceability

Design links are not acceptance evidence. A dash means the implementation or regression is not yet available.

| ID | Short requirement | Phase | Implementation / design | Test or evidence | Status |
|---|---|---|---|---|---|
| R01 | Plugin-first platform; GitHub URL installs and curated store; official and community modules use same SDK. | 5–6 | Scoped SDK and package manager | P6 installs and signed catalog tests | P6 LOCAL EVIDENCE |
| R02 | Browser-first, localhost and internal network access, Docker; responsive tablet support. | 2,3,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R03 | Single Civitai account per installation; mandatory OAuth; verified Supabase enrollment; no Civitai tokens in online DB. | 3 | Separate provider verification, pending receipt and verified enrollment in core identity and vault | Actual 4.0 browser OAuth, UserInfo and pending state; fixture enrollment and isolated legacy SQL | OAUTH LIVE VERIFIED; ENROLLMENT BLOCKED |
| R04 | Open independent modules; reviewed store pins specific releases; restrict arbitrary backend/system execution. | 5–6 | Pinned manifests, scoped consent and signed reviews | P6 integrity and browser tests | P6 LOCAL EVIDENCE |
| R05 | Civitai capabilities, local data, jobs and approved external APIs through SDK; shared online storage owner-approved only. | 4–6 | Archive, gateway and mediated SDK capabilities | P4–P6 reports; hosted shared data not enabled | LOCAL EVIDENCE |
| R06 | Every optional app can be disabled; core auth, filters, network, settings and App Manager remain. | 2,5 | Optional modules and generation-bound consent | P2 and P5/P6 lifecycle regressions | LOCAL EVIDENCE |
| R07 | Hybrid shared SQLite; main DB strongly preferred; module data isolated by access layer. | 4–5 | P4 archive, gateway and Storage UI, [scoped integrity repair](../decisions/ADR-0027-archive-integrity.md) | Archive, repair and Storage tests | P4 LOCAL EVIDENCE |
| R08 | Core collects new metadata every configurable 12 or 24 hours; modules reuse it. | 4 | P4 archive, gateway and Storage UI, [dated feed and retry](../decisions/ADR-0028-dated-archive-listings.md) | Built scheduling and older-date workflows with isolated listings. Sampled live public historical reach only. | LOCAL FUNCTIONAL; LIVE COMPLETENESS UNVERIFIED |
| R09 | Strong official design system with custom module UI allowed. | 5,7 | Typed blocks, Daily Gallery, Time Machine, My Profile and Community client | [P7 evidence](../roadmap/p7-report.md), [current profile and parity evidence](../roadmap/foundation-preview.md). Full parity and hosted Community remain open. | IN_PROGRESS |
| R10 | Independent core/module updates; manual default, configurable auto-update. | 6,9 | Manual module update, rollback and reviewed staging | P6 package tests; core updater pending P9 | P6 LOCAL EVIDENCE |
| R11 | Stack priorities: maintainability, performance, installation, contributor ease, ecosystem maturity, in that order. | 0 | ADR-0001 | P0 stack comparison | P0 EVIDENCE |
| R12 | AI-first repo, enforced boundaries and regression protection; privacy and documentation gates. | 1 onward | guards / checks workflow | P1 negative controls | P1 EVIDENCE |
| R13 | Clean implementation; dedicated migration of local DB and settings. | 8 | [Archive-only transfer](../decisions/ADR-0026-legacy-archive-import.md) | Source preservation, repeat adoption, failure and built Gallery replay. Broader data and settings mapping open. | PARTIAL LOCAL EVIDENCE |
| R14 | Parallel development; eventually replace/delete old repo after migration and transition. | 10 | — | — | NOT_STARTED |
| R15 | Self-contained native installation and module packages; no user-installed language runtimes or build tools. | 6,9 | Prebuilt data-only app archives | P6 build and install test; native distribution pending P9 | P6 LOCAL EVIDENCE |
| R16 | Lightweight and cross-platform; ARM64 where it does not add complexity. | 0,9 | ADR-0001 | P9 performance and platform gates pending | DESIGN ONLY |
| R17 | Local-only diagnostics; no telemetry or device/log uploads. | 2,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R18 | Strict online Civitai requirement; Supabase outage exception for verified users with retries. | 3 | Bounded retry, fresh proof and waiting for first login, offline local fallback for prior enrollment | Actual provider verification; fixture-backed Playwright recovery and denial | FIXTURE VERIFIED; HOSTED DEPENDENCY DEFERRED |
| R19 | Collect all authorized metadata; global presentation filters. | 4–5 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R20 | Store submissions via Civitai DMs; owner review; hybrid revocation provisional. | 6 | Offline-signed review, withdrawal, security revocation | App Manager with fixture signed catalog; hosted deployment and real DM workflow not exercised | PARTIAL; HOSTED CATALOG DEFERRED |
| R21 | Monorepo for core and official apps; independent packages; community template. | 1,5–7 | Monorepo, independent typed app packages | Independent template, P6 Chromium install and [P7 official packages](../roadmap/p7-report.md); Community pending | LOCAL EVIDENCE |
| R22 | Replaceable GUI shell; traditional tabs first. | 2,5 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R23 | Hybrid settings UI; isolated validated namespaces. | 2,5 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R24 | Hybrid safe recovery; Safe Mode; protect data first. | 2,6,9 | P2 core shell and local services | P2 verification report | P2 EVIDENCE |
| R25 | User-initiated backups only; unlimited retention default, optional cleanup. | 4,8 | P4 archive, gateway and Storage UI | P4 report / archive and storage tests | P4 LOCAL EVIDENCE |
| R26 | Uninstall preserves module data by default; optional deletion; shared data retained. | 6 | Registry and per-module state isolation | P6 uninstall/retain/delete browser tests | LOCAL EVIDENCE |
| R27 | Research then production development; targeted validation of high-risk components only. | 0 | ADR-0001 / threat model | P0 report and Windows packaged SQLite probe | P0 EVIDENCE |
| R28 | Supabase free-tier resource limits formal design objective; no new central infrastructure without approval. | 0,3,6 | Free-tier budget, identity cache, conditional catalog cache | P3 and P6 local fixtures; hosted checks deferred | LOCAL EVIDENCE |
| R29 | Core-mediated communication; no hard optional-module dependencies. | 5 | Capability broker and module namespace isolation | P5 package and independent module checks | LOCAL EVIDENCE |
| R30 | Name Civitai Discovery; unofficial companion; separate clean repo. | 1,10 | README and web shell | P1 brand, browser and privacy evidence | P1 EVIDENCE |
| R31 | Three layers and mandatory shared artwork cards | 5,7 | [Ownership map](../CORE_MODULE_BOUNDARIES.md), shared SDK card, media, detail facts, collections and action controls, core enrichment and confirmed-missing relay evidence | Architecture negative controls, same-artwork Daily/Time Machine avatar and reaction cases, and Playwright skip/retry, focus, stale-media, scoped artwork facts, confirmed exclusions and collections across the three modules | LOCAL EVIDENCE. Remaining behavior tracked per parity row. |
| R32 | Locally persisted, shared creator and artwork viewing history | 4,5,7 | SQLite v2 owner-scoped store and SDK observer and presentation | v1 migration, owner isolation, shared-ID browser run, module display preference reload and confirmed-missing history navigation with no implicit seen write | LOCAL EVIDENCE. Legacy observation comparison remains open. |
| R33 | Independently verifiable v3 behavior within the three layers | 7 | [Behavior register](../V3_FEATURE_PARITY.md) | Per-row statuses and replay | OPEN |

## Behavioral parity evidence

For overlapping v3 functionality, use the [feature and control register](../V3_FEATURE_PARITY.md). A passed v4 module test is not evidence for a legacy behavior it did not exercise.

Community presentation and reports use the shared carousel and an owner-scoped bounded core receipt. See M10/C13 and `test_community_browser.py` plus `test_community_presentation.py`. Time Machine search and tab re-entry use the shared typeahead, owner-scoped stored progress, and an independently authorized history thumbnail path. See T02/T03/T06 and the browser and store tests referenced there. Both checkpoints have desktop and tablet evidence in the [Foundation Preview gate](../roadmap/foundation-preview.md).

Daily Gallery's calendar and selected build cover D02/D04 through separate read and build grants. The browser navigates local archive coverage without opening artwork, then tests explicit collection and rebuilding under stage failure. `test_gallery_calendar.py` denies artwork reads for a receipt query. `test_gallery_build_archive.py` verifies rollback on incomplete coverage or retired authority. Source, running browser evidence and gates remain in the behavior register and Foundation Preview tracker. D01 migrated startup remains open with D16.
