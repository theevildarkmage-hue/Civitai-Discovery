# Phase ledger

Date basis: America/Chicago. Baseline deef3e0 is the approved playbook only.

| Phase | Status | Requirements | Started | Ended / checkpoint |
|---|---|---|---|---|
| P0 — Reference and stack | PASSED | R11 R16 R27 R28 | 2026-11-26 | 2026-11-26 / 523d823 |
| P1 — Foundation | PASSED | R12 R21 R30 | 2026-11-26 | 2026-11-26 / 9eabe8c |
| P2 — Core shell | PASSED | R02 R06 R17 R22 R23 R24 | 2026-11-26 | 49f2c18; local browser, settings, recovery and diagnostics verified. Physical network acceptance is P9. |
| P3 — Identity | BLOCKED | R03 R18 R28 | 2026-11-26 | Implemented and fixture-verified enrollment/outage behavior. Actual 4.0 Civitai OAuth live-verified. Hosted Development enrollment and registered remote callback remain open. |
| P4 — Data | IN_PROGRESS | R05 R07 R08 R19 R25 | 2026-11-26 | b42e658; collection, archive, storage and backup work locally against listings fixtures. Live listing completeness and recovery/pacing parity not verified. |
| P5 — SDK | PASSED | R01 R04 R05 R06 R07 R09 R19 R21 R22 R23 R29 | 2026-11-26 | fdcc861; declarative implementation and actual package workflows verified locally. No arbitrary code runtime. |
| P6 — App Manager | BLOCKED | R01 R04 R05 R06 R10 R15 R20 R26 R28 | 2026-11-26 | 6d44e46; package lifecycle verified in actual browser with local fixtures. Hosted catalog deferred. |
| P7 — Official apps | IN_PROGRESS | R06 R09 R21 | 2026-11-26 | Daily Gallery, Time Machine, My Profile and Community client exercised with fixtures. Remaining v3 parity and authoritative Community service acceptance are open. |
| P8 — Migration | NOT_STARTED | R13 R25 | — | — |
| P9 — Distribution | NOT_STARTED | R02 R10 R15 R16 R17 R24 | — | — |
| P10 — Transition | NOT_STARTED | R14 R30 | — | — |

See the [functional audit and evidence map](functional-audit.md). Use the status labels above for phase exits. A browser verified against synthetic upstreams is real application evidence, but not provider or hosted-service acceptance. Feature development was paused for the audit.

| Acceptance dependency | Independent evidence | Not cleared by fixtures |
|---|---|---|
| Civitai OAuth registration and browser callback → private core access | Actual Civitai provider callback and UserInfo verified. First-time waiting and previous-member local fallback validated separately. | Full access also requires verified enrollment. Live refresh grant, remote callback and devices remain open. |
| Development identity and catalog → live P3/P6 and Community online operations | Signed and protected protocol fixtures, local SQLite, prior isolated legacy SQL and catalog signing. | Enabled and authorized non-production endpoint, live identity, catalog and Community policy. |
| Provider listings and account signals → P4/P7 data parity | Browser workflows with real core and synthetic protocol responses. | Live coverage, provider response map and account workflows. |
| v3 read-only source, P7 parity and P3/P4 data → P8 migration | Pinned source and early schema inventory. | Migration implementation, mapping and v3-to-v4 acceptance. |
| P3/P8 plus platform and distribution → P9/P10 | Developer builds only. | Supported native and container release, upgrade, rollback, scale and transition. |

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

The [v3 behavioral parity register](../V3_FEATURE_PARITY.md) now owns the granular parity gate. Local browser evidence does not close P7. Refer to its verification section for current results and the next work.

See the [P7 interim parity matrix](p7-report.md) and the [Community handoff](p7-community-handoff.md). Daily Gallery, Time Machine and My Profile have local feature evidence. Community implementation and hosted acceptance remain open.

The artist-first design checkpoint keeps P7 open. It adds the v4 workspace tabs and v3-style Daily Gallery while preserving app permissions and media boundaries. See [ADR-0014](../decisions/ADR-0014-artist-first-workspace.md) for the isolated read-only archive preview.

The behavioral audit executed 42 selected legacy regressions and inspected synthetic comparison captures at desktop and tablet. The v4 parity checkpoint verified Daily Gallery's inline wraparound and position controls and corrected light-theme logo contrast. The complete v4 gate passed 136 tests, with a fresh four-viewport carousel/decode replay. Next: D09, followed by the remaining card, ranking and history gaps. Hosted Supabase acceptance remains paused. P7 is not complete.

The boundary checkpoint assigns all approved requirements and 82 parity rows to the three layers in [CORE_MODULE_BOUNDARIES.md](../CORE_MODULE_BOUNDARIES.md). See [ADR-0015](../decisions/ADR-0015-shared-artwork-viewing.md). The full gate passed 140 tests before visual refinements. The final responsive, artwork, account/history and architecture replay passed 25 targeted tests. Ten more legacy cases passed. `artifacts/p7/time-machine/shared-id-*` compares the same synthetic artwork and viewing state through Daily Gallery and Time Machine. P7 stays open for provider-backed card capabilities, remaining legacy behaviors and hosted acceptance.

D09 now filters Daily Gallery before projection and carries the same media selection to recommendations, details, viewing, scoped actions and delivery. The shared SDK renders the selector for Daily Gallery and Community, retaining Community's existing page scope. The final combined gate passed 142 tests. Desktop and tablet captures were inspected and bundled at `artifacts/parity/boundaries-comparisons.zip`. D09 browser-scoped preference persists through reload; installation-wide preference compatibility remains open. Resume with C13: pass the same SDK carousel state into artwork details, add wrap/keyboard/focus and stale-response coverage, and verify that core policy and relay checks still hold. Do not wait on hosted Supabase for these local parity items.

The [Foundation Preview gate](foundation-preview.md) now tracks the launcher and account shell, dark/light baselines, C13 shared card/detail traversal, C04 exact large-carousel seek, and S09 authenticated exit flush. Playwright confirmed production asset bytes and both desktop/tablet widths. The full suite passed 145 tests, five pinned v3 media/carousel cases passed, and both desktop and tablet workspace demonstrations passed. Dated viewing and module settings remain in their existing authority layers. The milestone is not review-ready while independent parity rows remain open.

C05–C06 now share the scoped reaction/follow component inside Daily Gallery cards and details. The tablet replay exercises uncertain follow and reaction writes without replaying them. The complete gate passed 145 tests. After correcting the adjacent-card stretch, nine targeted browser cases passed and all eight visual reference captures still matched byte-for-byte. Resume scoped creator enrichment and grouped first-paint state using the exact v3 fixed creator protocol and freshness controls described in the preview gate. No hosted service or remote repository was used.

Daily Gallery now uses core-scoped creator decoration and grouped reaction reads. Browser replay covers bounded initial calls, protected avatar and artwork media, a held older response after a confirmed reaction, and reaction state on the next carousel work. Replayed legacy carousel state, follower freshness, card actions, worth-following, model filters, scroll and seen behavior in the read-only v3 sandbox. The legacy unavailable-preview suite also passed in Chromium and Edge. Recommendation explanations and the module-scoped viewed presentation preference are separate projections through the shared SDK. The full gate passed 151 tests, desktop and tablet update captures were inspected, and all eight shell baselines matched. The [Foundation Preview gate](foundation-preview.md) now reports a generated whole-requirement count. The milestone and Phase 7 remain open.

D15 now restores the Daily Gallery tab location only after a fresh scoped read matches the saved date, filters, generation and representative order. A browser replay clicked through App Manager while scrolled, then confirmed unchanged results restore the old offset, changed results and a new date reset it, and no artwork was marked seen by the jump. The tab strip stays visible during scrolling. Pixel comparison localized the eight changed shell captures to tab text compositing and the account-menu area, with no changes to gallery content. The desktop and tablet captures were inspected before refreshing the local baseline. The actual workspace demonstration passed at both widths, all eight final reference captures matched, and the complete gate passed 151 tests. D15 remains partial pending Time Machine and restart behavior.

R11 now has one versioned SQLite observation store for Daily Gallery, Time Machine and ranking. The pinned v3 follower freshness suite passed eight cases. The v4 verifier passed 153 tests. Inspected 1440 × 900 and 768 × 1024 captures in `artifacts/foundation/card-metadata` showed the stale count label with a working avatar and independent reaction state. The shared-ID Time Machine captures show the same observed follower count and selected Heart as Daily, plus a distinct zero count for another creator. The test replay caught duplicate concurrent profile calls and decoration being suppressed under provider rate limiting. Core now coalesces requests and serves known results even when no new provider read can start. All eight visual shell baselines matched. C02 and C15 remain incomplete until Community and remaining account-epoch cases are verified.

The C09/C14 checkpoint restored a bounded original-photo fallback for missing or invalid generated covers and added an explicit shared SDK retry for temporary failures. A browser replay changed the allowed rating between the generated and original reads and proved the original was not fetched. Healthy neighboring thumbnails continued to render. Inspected the desktop dark and tablet light captures under `artifacts/foundation/cover-recovery`, corrected the cramped retry label, and reran the browser cases. The final verifier passed 156 tests, all eight shell baselines matched, and workspace demonstrations passed at both widths. The pinned v3 unavailable-artwork suite passed eight Chromium and Edge scenarios. Confirmed-unavailable navigation and corrupt-but-successful browser decode remain separate acceptance work.

C14 now also covers real Chromium decode failure after a successful relay response. The browser replay uses a truncated PNG that passes the relay signature check, confirms a single reauthorized original, and confirms there is no second automatic original request after core has already served a corrupt original. It also checks that an offscreen cover is deferred, the next eligible cover still loads, and the explicit retry keeps keyboard focus usable. The production bundle gate passed 156 tests, the expanded desktop/tablet replay passed both cases, and all eight shell baselines matched. Inspected final captures in `artifacts/foundation/cover-recovery`. C14 is passed with local fixture evidence. Continue C09 independently at the [Foundation Preview continuation point](foundation-preview.md#continuation-point); confirmed-unavailable carousel navigation is not yet complete.

C09 now separates confirmed missing media from temporary failure in the shared card and viewer. Core only records short-lived, scope- and source-bound evidence. The built-browser tests exercised automatic skip, an exhausted creator, a late response after carousel navigation, a transient retry, a changed source for the same ID, and Time Machine reprojection without marking the old work seen. Screenshot review found a clipped video control on current Time Machine cards. The shared SDK now places it inside the artwork, and the browser test asserts its bounds. The pinned v3 missing-artwork suite passed all eight Chromium and Edge scenarios. The inspected fixture comparisons are in `artifacts/foundation/unavailable-artwork`; they compare behavior on equivalent error scenarios with distinct synthetic data. Continue C07 at the [Foundation Preview gate](foundation-preview.md). P7 and hosted acceptance remain open.

The complete build, architecture, privacy, lint, type and regression gate passed 162 tests. A final targeted replay also exercised confirmed-missing video playback in the two Daily Gallery viewports. The generated gate count is 8 passed, 68 partial, 0 failed, 1 blocked and 5 not implemented.

Daily Gallery's shared collection picker now uses the pinned v3 procedure and payload behind explicit module approval and separate provider scopes. The pinned v3 card-actions regression passed. The full local verification gate passed 167 tests, and a final targeted replay of the collection workflow, vault, and module contract passed 19 tests. Inspected the empty, available, and uncertain-write captures on desktop and tablet, adjusted the ellipsis and confirmation layout, and retested. All eight shell screenshot references still matched exactly. The active gate counts are 8 passed, 69 partial, 0 failed, 1 blocked and 4 not implemented. C07 remains partial until artist hide and the remaining adapters are browser-verified. Production and hosted Supabase were not used.

Daily Gallery also hides an artist on Civitai after explicit confirmation and fresh provider proof, using a distinct package and OAuth grant. The full verifier passed 169 tests, and the final focused replay passed all four artist-hide and collection cases. The latter replay rejected a supplied creator ID and revoked scope before transport, preserved the old mirror on uncertainty, and confirmed a successful hide survives reload and denies old media routes. Reviewed the two responsive confirmation layouts, corrected the overly wide dialog, and reused the same SDK layout for collections. Six shell references matched exactly. The two tablet-light comparisons differed only in the previously investigated nav border and text compositing region, and the reference was not replaced. No product style or element changed in that region. C07 remains partial pending Time Machine and Community adapters.

C07 is now passed with local fixtures. The shared menu runs in the archive window, the followed history walk, and Community's current verified presentation. The browser replay saves the exact historical work, reprojects Daily after a Time Machine hide, and rejects a previous Community-page artwork. The first Community replay exposed a compact-card footer intercepting Hide clicks. Moving the menu to the shared card layer and keeping it clear of the video control corrected the defect. Inspected completed responsive screenshots in `artifacts/p7/time-machine` and `artifacts/p7/community`. Provider scope parsing also preserves v3's ordered list response without merging ungranted permissions. The full gate passed 169 tests. The normal tablet reference capture now occurs before the separate retry scenario, and all eight existing strict baselines matched without recording new references. The gate count is 9 passed, 68 partial, 0 failed, 1 blocked and 4 not implemented.

C02 and C15 now reuse the core follower, avatar and reaction broker in Community using its current presentation. Community requests an independent read-only reaction permission. Browser tests confirmed first-paint grouping for two visible items, a working protected avatar and missing-avatar fallback, and refusal to return an earlier account's held response. Reviewed responsive Community and account-transition captures and fixed the Daily card's ellipsis and account control collision. C04 now includes browser-generated touch pointer verification against a 33-work card, including a non-sampled exact position. Inspected both tablet themes, corrected the light-theme Go button contrast and reran the cases. All 170 tests passed, all eight visual references matched, and the pinned v3 carousel reaction regression passed. The gate count is 12 passed, 65 partial, 0 failed, 1 blocked and 4 not implemented.

C01 is passed. The shared card formats an absolute selected archive date in Daily Gallery and the independently verified work date in Time Machine and Community. Two works by the same Time Machine creator display their distinct chronological dates. Inspected the responsive comparisons. The date text was the only intended visual change, with small independently checked compositor edge differences. Updated the local references after inspection. The 15 combined browser cases, both workspace demonstrations, and all 170 verification tests passed. The gate count is 13 passed, 64 partial, 0 failed, 1 blocked and 4 not implemented. The pinned v3 detail tags, navigation and scroll replays passed as references for the continuing C08 work.

C08 gained shared artwork facts on Daily Gallery, Time Machine and Community. The broker rejects unapproved targets and stale viewers, and returns only bounded metadata for an exact authorized artwork. The viewer does not emit provider markup or raw resource URLs. Tests exercise the clipboard, independent detail scrolling, stale request cancellation, temporary recovery and a fresh content exclusion. Desktop-dark and tablet-light overview, expanded and restricted captures were inspected under `artifacts/foundation/artwork-facts`. The full verifier passed 172 tests. Six shell captures matched exactly. The two desktop-dark captures had the same small rasterization difference on card-control edges, inspected side by side with no layout or behavior change. Their references were not replaced. C08 remains partial. C10/C11 reference work replayed all six pinned v3 verification cases. See the [Foundation Preview continuation point](foundation-preview.md#continuation-point) for the remaining requirements.

C10 is passed with isolated local transport. The shared deck now gates a single muted inline player on v3's visible share and dwell thresholds, preserves a manual pause, and releases it on offscreen, modal and tab transitions. Core independently authorizes optional bounded poster requests and does not treat a missing still as missing artwork. Actual browser runs found and corrected an occlusion resize bug and an overlapping video control in compact Community cards. The final 11 targeted browser cases and all 174 verification tests passed. The four tablet shell references matched exactly. Each desktop shell comparison again differed on 141 card-edge pixels in the same small previously inspected raster region, with no layout change. References were retained. The count is 14 passed, 63 partial, 0 failed, 1 blocked and 4 not implemented. Continue C11 while Phase 7 remains open.

C11 is passed with local fixtures. The shared SDK now manages bounded loading, stall recovery and preserved native playback state. The real browser played a partial MP4, stopped for its next byte range, rebuilt its decoder and resumed near the stall point at the prior speed, volume and mute. It verified a finite inline retry budget, intentional retry, native pause, stale failures and media removal from the DOM on close. Also replayed the same synthetic MP4 used by the pinned v3 tests. Responsive retry captures exposed poor light-mode contrast and a duplicate play control, both corrected and verified. The architecture guard rejects direct video elements in shell and module source. The full verifier passed 177 tests, and both workspace demonstrations passed. The shell references still show only intermittent differences at the previously inspected card-control edges and were not replaced. The gate count is 15 passed, 62 partial, 0 failed, 1 blocked and 4 not implemented.

C08 now reuses the existing content mirror for eligible on-demand details. A cached read does not advance the observation timestamp. Core rejects a changed owner, grant, rating or creator before a follow-up tag call and revalidates the result before delivery. The two responsive browser scenarios proved persistent authenticated tag reuse, confirmed empty versus malformed evidence, early denial of a reclassified artwork, visible creator artwork count and a validated creation timestamp. Screen captures were inspected. The 177-test verifier also covered this checkpoint. C08 remains partial because the visible collection behind the viewer still needs safe reprojection after a new exclusion and the remaining legacy tag and navigation cases.
