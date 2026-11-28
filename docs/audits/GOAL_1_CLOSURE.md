# Foundation Stabilization closure re-audit

**Status:** ready for independent closure verification at `dda2ade79a83537f0edb40c0361d0e899973d4a3`. Reopened after independent review of `427a1fa533026d99bd4a895490574819284ebbfc`. The three green runs on that earlier commit did not establish closure. Goal 2 has not begun.

Core, shell and fixture changes were checkpointed in `5c96b5d`. Targeted evidence included 169 application and fixture cases, 125 core and architecture cases, 122 final focused cases, both real expiry browser cases, the isolated App Manager recovery case, and both mypy target platforms. These overlap and are not a total suite count. The exact implementation receipts below cover the subsequent privacy, ranking, test and Gallery activity changes.

The baseline re-audit independently inspected all six Windows and Ubuntu jobs from [attempt 1](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/1), [attempt 2](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/2) and [attempt 3](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46118408275/attempts/3). Each ran 622 tests and all nine stages. The auditor did not finish the separate local gate or inspect our untracked originals. These runs are historical, not evidence for the closure candidate.

## Six mandatory items

In the commands below, `V` means `uv run --locked python scripts/verify.py --pytest`. Test evidence uses synthetic owners/providers and disposable archives. The exact final counts and implementation SHA are recorded separately below.

| Item | Baseline and change | Runnable proof and residual risk |
| --- | --- | --- |
| SH-01 / SH-HTTP-N1 | Independent real Chromium probe crossed the cookie lifetime. The expired tab sent no session and received 204 while the vault and collection remained live. The route now accepts a separate grant-bound withdrawal proof and distinguishes local withdrawal, pending cancellation and no match. Grant replacement fences background collection and selected build writes. | `V tests/e2e/test_oauth.py tests/integration/test_identity.py tests/integration/test_gallery_build_archive.py`. Real expiry and held collector, intentional 409, tampered/displaced sessions and outage fixture. Remote revocation remains best effort. No claim that an already accepted provider operation can be undone. |
| DP-03 / DATA-N3, N4, N5, N7, N8 | Independent process reproduced missed mid-file damage and mutation or loss of a WAL. The CLI validates a disposable image first. Zero existing bytes are recovery, not a new installation. Backup proof binds owner, name and bytes to the installation vault key. Failed replacement rolls back sidecars and removes the duplicate retention only if rollback succeeded. | `V tests/e2e/test_settings_startup_browser.py tests/e2e/test_storage_restore_recovery_browser.py tests/integration/test_archive.py`. Actual child bootstrap reports damage and never opens saved evidence, unauthenticated access stays closed, browser restore rejects a different owner's backup, and failure preserves the original. Legacy unbound snapshots need a separate migration decision. |
| PA-N1 / SEC-PKG-N2 | Corrupt tag cache is retained, evidence returns to unknown, and a fresh check can persist. A redundant revocation copy can repair one damaged file without dropping known negatives. Losing all verified copies pauses managed installs, with safe uninstall still possible. | `V tests/integration/test_content_policy.py tests/integration/test_packages.py`. Validate at startup and at runtime, prove unknown, checked exclusion and safe outcomes separately, and prove denial after repair and restart. Total loss of replicas requires an operator's verified copy. |
| DP-01 / DATA-N1, N2 | Independent baseline collected about 1,710 fixture pages in 20 seconds in the control and 12 under persistent module failure. A diagnostic exception also killed the worker. Optional lanes now have independent backoff and exception isolation. | `V tests/integration/test_capture_schedule.py tests/integration/test_verification_watchdog.py`. Real durable feed progress through persistent module-job, catalog and staging faults, recovery despite diagnostics failure, bounded quiet children and clean shutdown. Process-exit exceptions are not treated as recoverable service faults. |
| Evidence | Corrected original row status and claim boundaries. Added an individual findings index and distinct evidence axes. | `uv run --locked python scripts/parity_progress.py`. The historical audit and unchanged screenshot originals remain separate from current candidate evidence. |
| PA-05 / PA-08 | The two independent switch swaps and omitted rotated-grant write survived earlier coverage. A loopback HTTP matrix now checks all eight settings combinations against summary and actual served cards. A different provider grant pair must be durable and usable after reopening. | `V tests/integration/test_content_policy.py::test_http_filter_switches_independently_control_actual_gallery_projection tests/integration/test_identity.py::test_rotated_provider_grant_is_persisted_before_a_restart_can_read_it`. Both intact tests passed. Three isolated altered-code controls failed the intended switch or persisted-grant assertions. |

The secondary Gate B replay also rejected the independent legacy receipt control C-M7b and nine additional Community controls (RV5, RV10 and RV12–RV18). The latter cover definitive mappings, quota shape, no retry after a definitive browser denial, invalid error envelopes and decoder failure. The intact focused suite passed 26 tests. A separate comparison against v3.0.2 at `6a4f87a` passed all ten rank and signal regressions, including four deterministic populations of 50 creators and exact order for both ranking views. Recreate that fixture with `uv run --locked python -B scripts/legacy_recommendation_oracle.py <pinned-v3-directory> <temporary-output> --seeded` after verifying the v3 revision. These are local fixture results.

## Hosted discovery during closure

Candidate `6448c55d0cb0ad239fa67311b10989e6b21c66ca` passed all nine Windows local stages with 661 tests. Its [first hosted attempt](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46164027036/attempts/1) passed Ubuntu but failed Windows. After importing follows and reactions, tablet Emerging never offered Prepare recommendations. The hosted log did not capture the browser's status request outcome. Fourteen focused reruns of the unmodified local scenario passed, so the precise source of the hosted interruption is unconfirmed.

Two controlled browser faults independently reproduced the missing handoff in the actual built application. In one, the first activity status read failed. In the other, the backend accepted the only import request but its reply was lost. The shell now rechecks transient status failures with at most two read retries per failure sequence. It reconciles a completed generation immediately, retires displaced reads, and never retries an import request automatically. The two focused cases in `test_large_lane_browser.py` require one mutation, real subsequent status reads and the exact resumed ranking and rendered media. They do not simulate a successful import. The failed hosted attempt does not count toward the final exact-SHA sequence.

The independent 500-creator restart replay on `6448c55` finished in seven passes with zero pending checks, no duplicate trait fetches and all 500 For You entries. The 10,000-creator normal run produced the same full ordered arrays as the single-batch fixture reference for For You and Emerging, with no duplicate trait requests. The bounded run needed 106 passes and at most 26 requests in any pass. Neither test uses live input or proves a suitable release workload.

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

## Exact implementation acceptance evidence

The executable candidate is `dda2ade79a83537f0edb40c0361d0e899973d4a3`. This record is a documentation-only follow-up. None of its edits change the source or tests exercised by the receipts below. The resulting evidence is ready for independent closure verification. It is not an independent auditor's sign-off or a stable-release authorization.

| Gate | Command and evidence | Result |
| --- | --- | --- |
| Exact clean Windows checkout | `uv sync --locked`, `npm ci --ignore-scripts` and `uv run --locked python scripts/verify.py`, Node 24.22.3, local receipt `run-26j42mbw` | All nine stages. 663 tests passed, one existing dependency deprecation warning. |
| Unchanged local visual comparison | `uv run --locked python scripts/verify.py --visual`, receipt `run-jw07iz4e` | Eight of eight original Gallery and account images matched byte-for-byte, desktop and tablet, light and dark. |
| Local privacy and source publication | `uv run --locked python scripts/guard.py --history`, pre-commit and pre-push controls, exact tree/mode cross-check through GitHub's Git tree API | Passed. All 474 implementation file modes and blob IDs matched the source-only public tree. |
| Local distribution and dependency proof | Two `uv build --no-sources` runs using the same source epoch, `npm audit --audit-level=high` and `pip-audit --local --skip-editable` | Byte-identical wheel and source archive. Both dependency checks passed. No package or native artifact was published. |

The first strict capture rejected all four desktop PNGs, differing by 141 pixels per image and no more than two RGB channel levels. Fresh captures from earlier source produced the same raster variant. The unmodified Playwright scenarios then ran in isolation. Two transient browser warm-up captures and two animation frames preceded each saved diagnostic image. Both desktop pairs matched on their third isolated recapture. The four exact tablet images came from the full gate. The exact desktop and tablet outputs were visually inspected. No reference, image pixels, comparison, assertion or verification budget was edited. Retain the failed first comparison as evidence of a nondeterministic capture environment.

The earlier intermediate failed watchdog setup probe at `05707ed` exited before its synthetic hang was collected. Eight unchanged focused reruns passed and the final full local and hosted runs included the same watchdog assertions. The failed intermediate is not counted as a pass. Neither is the hosted tablet failure at `6448c55` described above.

| Hosted attempt at the implementation SHA | Ubuntu | Windows |
| --- | --- | --- |
| [1](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46168308493/attempts/1) | 663 tests, nine stages | 663 tests, nine stages |
| [2](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46168308493/attempts/2) | 663 tests, nine stages | 663 tests, nine stages |
| [3](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46168308493/attempts/3) | 663 tests, nine stages | 663 tests, nine stages |

Each hosted attempt was a complete run, with both job conclusions and setup, history scan, browser install, local gate, build and dependency advisory steps verified against the job records and log summaries. The workflow ran verifications with isolated provider fixtures. This is not live Civitai, hosted Supabase, physical LAN, native distribution or production verification.

### Residual limits and independent review

- The same-core 13,000-creator isolated service replay converged after 127 passes without duplicate traits or pending evidence for the retained subset. Its existing 12,012-cover limit omits 988 candidates. This is a scale limitation, not proof of 13,000-creator parity or a release-sized workload.
- The approved tag and package revocation paths fail closed while evidence is unavailable. Recovery after loss of every verified revocation copy requires a trusted copy. Historical owner-unbound archive backups are not accepted as current-owner proof.
- Parity remains 67 passed, 3 fixture-only, 1 intentional difference, 10 partial and 1 hosted-blocked. The row-level register explains why a successful runtime suite does not promote those dispositions. Read the requirements trace, per-finding ledger and evidence matrix together.
- Independent review should replay the real cookie-expiry withdrawal with a held collection job, verify WAL bytes before startup opens SQLite, vary trust-copy damage, and review the Gallery recovery without replaying an accepted import. Recheck the conditional use of the original screenshots, inspect the failed intermediate evidence, and confirm privacy policy behavior without requesting private denylist contents.
- Owner decisions for branding, release trust policy, E1–E4, branch protection, private vulnerability reporting and historical backup compatibility remain open. No Goal 2, production interaction, hosted Supabase, binary publication or release occurred.
