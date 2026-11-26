# Phase ledger

Date basis: America/Chicago. Baseline deef3e0 is the approved playbook only.

| Phase | Status | Requirements | Started | Ended / checkpoint |
|---|---|---|---|---|
| P0 — Reference and stack | PASSED | R11 R16 R27 R28 | 2026-11-26 | 2026-11-26 / 523d823 |
| P1 — Foundation | PASSED | R12 R21 R30 | 2026-11-26 | 2026-11-26 / 9eabe8c |
| P2 — Core shell | PASSED | R02 R06 R17 R22 R23 R24 | 2026-11-26 | 2026-11-26 / 49f2c18 |
| P3 — Identity | BLOCKED | R03 R18 R28 | 2026-11-26 | Local checkpoint a6bfcc8; owner deferred hosted Supabase gate |
| P4 — Data | PASSED | R05 R07 R08 R19 R25 | 2026-11-26 | 2026-11-26 / b42e658 |
| P5 — SDK | PASSED | R01 R04 R05 R06 R07 R09 R19 R21 R22 R23 R29 | 2026-11-26 | fdcc861 |
| P6 — App Manager | PASSED | R01 R04 R05 R06 R10 R15 R20 R26 R28 | 2026-11-26 | 2026-11-26 / 6d44e46; hosted catalog deferred |
| P7 — Official apps | IN_PROGRESS | R06 R09 R21 | 2026-11-26 | Daily Gallery, Time Machine and My Profile local checks; Community and hosted acceptance pending |
| P8 — Migration | NOT_STARTED | R13 R25 | — | — |
| P9 — Distribution | NOT_STARTED | R02 R10 R15 R16 R17 R24 | — | — |
| P10 — Transition | NOT_STARTED | R14 R30 | — | — |

## P0 working plan

Pin main and stable, review provenance, inventory from exported sources, characterize parity and validate baseline workflows. Compare stack and quota constraints. Use the pinned legacy synthetic harness with a disposable profile, desktop and tablet browser evidence, and record limitations. No production or published artifacts.

P0 evidence and reproduction are in [the phase report](p0-report.md). Advance to P1 governance and the real health shell smoke.

## P1 working plan

R12/R21/R30: implement mechanical dependency and privacy checks, cross-platform CI, locked packaging and a loopback health shell. Prove negative controls and smoke on built assets in a clean checkout. Runtime auth is out of scope; no provider traffic.

See [P1 phase report](p1-report.md), tested implementation 6bcde9d. Advance to P2.

## P2 working plan

R02/R06/R17/R22–R24: core routes with zero modules, tab and alternative navigation registry, atomic namespaces, strict network configuration, bounded diagnostics and persistent boot receipts. Test real loopback server, authorized fixture only, invalid settings, responsive screenshots and safe-mode recovery.

See [P2 phase report](p2-report.md). Advance to P3 identity and service boundary.

## P3 working plan

R03/R18/R28: preserve identity-only enrollment, stable ID and rotating grants, enforce protected browser sessions, independently verify Edge and DB policy, and test distinct outage/denial behavior. Keep live provider and actual remote registration proof separate.

See [P3 phase report and exact resume action](p3-report.md). Local build, browser, regression and isolated SQL evidence are green. The owner later deferred live Supabase verification and authorized proceeding with independent phases.

The owner authorized the signed-in Civitai account and Development Supabase. The configured Development project is inactive and its Edge hostname does not resolve. Resume or identify the active Development endpoint, verify the challenge, then run the live browser workflow. Production is not a fallback.

## P4 working plan

R05/R07/R08/R19/R25: partitioned listing coverage, shared SQLite, persistent scheduling, filtered previews and manual data protection. Test malformed pages, interruption, duplicate handling, separate visibility, backup custody and the built Storage workflow. See [P4 report](p4-report.md).

## P5 working plan and handoff

R01/R04–R07/R09/R19/R21–R23/R29: validate data-only module manifests and consent, isolate activation/configuration/API authority, prove external build with the same schema and inspect responsive apps. See [P5 checkpoint](p5-checkpoint.md) for the exact remaining jobs, media and security steps.

[P5 completion report](p5-report.md) records the media and persisted-job validation. P6 can proceed locally without hosted Supabase acceptance.

## P6 working plan

R01/R04–R06/R10/R15/R20/R26/R28. Use a no-execution prebuilt package, validated assets, atomic generations, namespace custody, owner-signed store and locally rehearsed withdrawal/revocation. Verify the real browser and keep hosted Supabase deferred. See [P6 report](p6-report.md).

## P6 working plan and evidence

See the [P6 report](p6-report.md) for the signed catalog, installer, browser validation and deferred hosted scope.

## P7 working plan and evidence

See the [P7 interim parity matrix](p7-report.md) and the [Community handoff](p7-community-handoff.md). Daily Gallery, Time Machine and My Profile have local feature evidence. Community implementation and hosted acceptance remain open.
