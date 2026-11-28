# Foundation Stabilization closure re-audit

**Status:** reopened after independent review of `427a1fa533026d99bd4a895490574819284ebbfc`. The three green runs on that commit did not establish closure. The implementation and test checkpoint requires a new exact-SHA gate and independent review. Goal 2 has not begun.

Core, shell and fixture changes were checkpointed in `5c96b5d`. Targeted evidence included 169 application and fixture cases, 125 core and architecture cases, 122 final focused cases, both real expiry browser cases, the isolated App Manager recovery case, and both mypy target platforms. These overlap and are not a total suite count. The subsequent privacy and evidence changes are part of the final candidate, which requires its own receipts.

The baseline re-audit independently inspected all six Windows and Ubuntu jobs from [attempt 1](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/1), [attempt 2](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/2) and [attempt 3](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/3). Each ran 622 tests and all nine stages. The auditor did not finish the separate local gate or inspect our untracked originals. These runs are historical, not evidence for the closure candidate.

## Six mandatory items

In the commands below, `V` means `uv run --locked python scripts/verify.py --pytest`. Exact final counts and the implementation SHA will be recorded only after the gated run. Test evidence uses synthetic owners/providers and disposable archives.

| Item | Baseline and change | Runnable proof and residual risk |
| --- | --- | --- |
| SH-01 / SH-HTTP-N1 | Independent real Chromium probe crossed the cookie lifetime. The expired tab sent no session and received 204 while the vault and collection remained live. The route now accepts a separate grant-bound withdrawal proof and distinguishes local withdrawal, pending cancellation and no match. Grant replacement fences background collection and selected build writes. | `V tests/e2e/test_oauth.py tests/integration/test_identity.py tests/integration/test_gallery_build_archive.py`. Real expiry and held collector, intentional 409, tampered/displaced sessions and outage fixture. Remote revocation remains best effort. No claim that an already accepted provider operation can be undone. |
| DP-03 / DATA-N3, N4, N5, N7, N8 | Independent process reproduced missed mid-file damage and mutation or loss of a WAL. The CLI validates a disposable image first. Zero existing bytes are recovery, not a new installation. Backup proof binds owner, name and bytes to the installation vault key. Failed replacement rolls back sidecars and removes the duplicate retention only if rollback succeeded. | `V tests/e2e/test_settings_startup_browser.py tests/e2e/test_storage_restore_recovery_browser.py tests/integration/test_archive.py`. Actual child bootstrap reports damage and never opens saved evidence, unauthenticated access stays closed, browser restore rejects a different owner's backup, and failure preserves the original. Legacy unbound snapshots need a separate migration decision. |
| PA-N1 / SEC-PKG-N2 | Corrupt tag cache is retained, evidence returns to unknown, and a fresh check can persist. A redundant revocation copy can repair one damaged file without dropping known negatives. Losing all verified copies pauses managed installs, with safe uninstall still possible. | `V tests/integration/test_content_policy.py tests/integration/test_packages.py`. Validate at startup and at runtime, prove unknown, checked exclusion and safe outcomes separately, and prove denial after repair and restart. Total loss of replicas requires an operator's verified copy. |
| DP-01 / DATA-N1, N2 | Independent baseline collected about 1,710 fixture pages in 20 seconds in the control and 12 under persistent module failure. A diagnostic exception also killed the worker. Optional lanes now have independent backoff and exception isolation. | `V tests/integration/test_capture_schedule.py tests/integration/test_verification_watchdog.py`. Real durable feed progress through persistent module-job, catalog and staging faults, recovery despite diagnostics failure, bounded quiet children and clean shutdown. Process-exit exceptions are not treated as recoverable service faults. |
| Evidence | Corrected original row status and claim boundaries. Added an individual findings index and distinct evidence axes. | `uv run --locked python scripts/parity_progress.py`. The historical audit and unchanged screenshot originals remain separate from current candidate evidence. |
| PA-05 / PA-08 | The two independent switch swaps and omitted rotated-grant write survived earlier coverage. A loopback HTTP matrix now checks all eight settings combinations against summary and actual served cards. A different provider grant pair must be durable and usable after reopening. | `V tests/integration/test_content_policy.py::test_http_filter_switches_independently_control_actual_gallery_projection tests/integration/test_identity.py::test_rotated_provider_grant_is_persisted_before_a_restart_can_read_it`. Both intact tests passed. Three isolated altered-code controls failed the intended switch or persisted-grant assertions. |

## Test exceptions reviewed

These are explicit review items for the owner, not implied waivers or an authorization to raise the verification budgets.

| Exception | Disposition and why | Check |
| --- | --- | --- |
| E1 | A retired gallery may cancel a requested cover as well as a gallery page. The bounded old-scope check is justified because the shared deck intentionally retires requests on navigation. The current window is not exempt and other failures remain rejected. | `test_gallery_append_browser.py` pins the abort reason, app, day, cover kind and original artwork IDs, the intended 503, and replacement content. |
| E2 | Retain the 42-second enclosing expectation for the specific authenticated recovery workflow. It exercises the real 36-second retry and native browser media timing under actual relay contention. A virtual performance clock can disagree with the browser's networking clock. Do not apply this wait to other assertions. | `test_enrolled_gallery_during_outage.py` requires real loopback 429 then 200, checked decode, current DOM and automatic recovery. |
| E3 | Retain the 15-second bound only on the larger content-filtering workflow. A 240-artwork batch uses 20 serial requests at the provider pacing interval, then waits for a subsequent browser poll. The same test requires every intended ID exactly once and proves excluded media never appears. | `test_content_controls_browser.py` covers desktop, tablet and phone on the built app. |
| E4 | The three cases synchronize with bounded, observed worker completion before advancing their browser clocks. The original browser-side visibility checks remain. These are completion barriers, not retries or skipped work. | `test_core_update_browser.py`, `test_legacy_archive_browser.py`, and `test_profile_fingerprint_browser.py`. |
| E5 | The test waits for the client to actually schedule the second retry, then advances the fixture clock. The observation now has an explicit five-second bound. It does not wait 66 wall-clock seconds or waive any enrollment and consent checks. | `test_oauth_enrollment_outage.py`. |

## Gate C operating measurements

Re-ran the independent audit's full-width synthetic SQLite benchmark on the closure working tree before final commit. The following p95 values are database- or application-service measurements, not browser or deployed HTTP latency. Each day had 50,000 or 200,000 generated records and about 27,000 or 108,000 visible PG and PG-13 records. Gallery, navigation and overview used 12 independent calls per corpus. The Time Machine scenario used 20 calls against 2,000 followed creators with 150 seeded records each. No live reads were performed.

| Fixture rows in one archive day | Gallery first page | Carousel older | Archive overview | Time Machine |
| ---: | ---: | ---: | ---: | ---: |
| 50,000 | 366 ms | 74 ms | 4 ms | 584 ms |
| 200,000 | 1,542 ms | 276 ms | 9 ms | 800 ms |

The provisional 100 ms first-page objective remains unmet. The original audit's hardware and operating load are not controlled, so the results cannot certify a speedup. Realistic history depth, a combined one-million-row library, low memory, boot copy cost, production deployment and owner-approved budgets remain separate gates. Each related Gate C row specifies a maintainer or decision owner and a required check.

## Owner decisions and protected scope

- Recorded 2026-11-28 from the supplied owner directives. Preserve fail-closed filtering and remove the known hidden-tag capacity ceiling with bounded continuation (PA-02). Strip unnecessary current-header provenance without visible change or history rewrite (PV-04). Keep the declarative package model for Goal 1 only (AR-01). No production, hosted Supabase, live provider, binary or release work is authorized here.
- Still owner-controlled. Ratification of the playbook amendments as a whole (AR-09), branding beyond the already approved source asset (PV-15), adoption of first-party domain evidence as a release policy decision (SH-07), branch protection and private vulnerability reporting, acceptance of E1–E4, native distribution and broader backup scope. No credentials were rerouted.
- The current result is evidence for independent closure verification. It does not replace an independent decision, authorize Goal 2, or promote a Foundation Preview to a stable release.
