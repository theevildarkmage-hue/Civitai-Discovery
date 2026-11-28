# Foundation Preview independent-review handoff

This handoff records a historical local checkpoint and its reproducible review procedure. It is not sign-off for a later commit. The current independent findings and commit-specific acceptance are tracked in the [Foundation Stabilization ledger](../audits/INDEPENDENT_AUDIT_REMEDIATION.md). D11 was live-verified at the recorded historical checkpoint. The [pre-GitHub audit](../audits/PRE_GITHUB_AUDIT.md) is authoritative for the evidence and publication restrictions. The [parity register](../V3_FEATURE_PARITY.md) documents each requirement.

## Candidate and evidence

The earlier register at `7f6bf50f9c6fbf1491780e865833e91e070985e9` recorded **81 passed, zero partial, zero failed, one blocked, and zero unimplemented**. The new review distinguishes fixture-only rows from passes. M07, hosted Supabase, remains deferred. Production remained untouched and no remote was created or used.

| Gate | Evidence at this checkpoint |
| --- | --- |
| Full regression, architecture and security | `artifacts/verification/run-3ptmeusx` passed all nine stages on `7f6bf50`, with **502 tests passed** in 14 minutes 25 seconds of pytest time. The other stages covered the privacy and architecture guard, parity tracker, Python formatting, lint and types, browser formatting and types, and the production browser bundle. |
| Exact visual regression | Bounded comparison `run-_0cvqqab` passed all **8 original references** for the same build after isolated recapture. The inspected exact evidence is under `artifacts/pre-github-audit/visual-exact`. The first rendering-drift receipt is retained, and no references or tolerances changed. |
| Responsive browser behavior | The integrated Storage and Daily Gallery migration drove the real signed-in shell and package on desktop dark and tablet light. Review captures are under `artifacts/foundation/legacy-personal/worktree/artifacts/foundation/legacy-viewing-browser`. The main Gallery cases use production build assets at both resolutions in both themes. |
| Live boundaries | The actual application completed Civitai browser OAuth and displayed enrollment pending without contacting Supabase. D11 separately passed a consented minimal-grant provider read. The [pre-GitHub audit](../audits/PRE_GITHUB_AUDIT.md) records the redacted results and fixture persistence evidence. Neither verifies hosted enrollment or Community authority. |

Verification receipts and screenshots are ignored local artifacts. Use the recorded cases to recreate them on a separate review installation. Do not share personal archive imports or screenshots from a real account.

The inspected responsive workflow sheets are `artifacts/foundation/review-workflows-e55bfad.png` (Community, My Profile, Settings and staged update) and `artifacts/foundation/review-recovery-e55bfad.png` (Time Machine, content mirror and Gallery during simulated enrollment-service outage). They supplement, not replace, the unmodified visual reference check.

| Review concern | Start with these acceptance cases |
| --- | --- |
| Shell, artwork and shared interaction | `test_daily_gallery.py` checks the served HTML, script and stylesheet against the build and exercises responsive Gallery and the account menu. `test_artwork_interactions_browser.py` and `test_time_machine_browser.py` exercise the shared controls and chronological workflow. |
| OAuth, isolation and outages | `test_oauth.py` and `test_oauth_enrollment_outage.py` exercise the OAuth and enrollment split through the browser with controlled provider responses. `test_enrolled_gallery_during_outage.py` checks local access for a verified prior member and explicit denial handling. |
| Policy and media | `test_content_controls_browser.py`, `test_profile_content_browser.py` and `test_cover_recovery_browser.py` exercise independent filters, protected read paths and safe recovery. `test_session_read_recovery.py` checks status refresh without replaying an action. |
| Modules, migration and release trust | `tests/architecture/test_guard.py` enforces dependency direction and reuse. `test_packages_panel.py`, `test_legacy_viewing_browser.py` and `test_core_update_browser.py` exercise permissions, source protection and managed release controls. The two-package Windows acceptance is separately documented in ADR-0049. |

## Reproduce locally

Use the repository-pinned Python and Node versions and the uv version in [local development](../../CONTRIBUTING.md).

```sh
uv sync --locked
npm ci --ignore-scripts
uv run --locked playwright install chromium
uv run --locked python scripts/verify.py
uv run --locked python scripts/verify.py --visual
```

Exact visual comparison requires the approved local reference PNGs and equivalent browser, OS and font rendering. It does not record replacements. See the [verification guide](../operations/verification.md) for timeouts, receipts and diagnostic repeats.

Run `uv run --locked python tests/demo_workspace.py --headed` for a disposable, signed-in browser demonstration without hosted dependencies. Add `--tablet` for the tablet viewport. The normal source launch is `uv run --locked discovery`. A new installation can reach Civitai sign-in, but it cannot enroll a new user without an approved Discovery enrollment service. Use the fixture demonstration for workspace review while the hosted gate is deferred. For local managed Windows installation and update, see [local core releases and updates](../operations/core-updates.md).

## Recommended independent audit

1. **Architecture.** Check that modules configure the shared SDK and depend on declared capabilities. Trace artwork display, interaction and viewing history to their single core authority. Verify that a package cannot bypass the broker. Start from the [ownership map](../CORE_MODULE_BOUNDARIES.md).
2. **Security.** Review OAuth and enrollment separation, session revalidation after account changes or outages, stale policy and provider read handling, media eligibility, explicit mutation confirmation and no uncertain-write replay. Inspect package signature and revocation handling and verify that importing a v3 profile cannot leak data between owners or change the source. Start from the [threat model](../security/threat-model.md).
3. **Functional and visual.** Use the same authorized fixture archive in pinned v3 and the built v4. Exercise Daily Gallery, Time Machine, My Profile, Community and app install/remove. Check account/settings/storage behavior, visual captures in both themes at desktop and tablet sizes, privacy-related counts and actual media failure/recovery. Observe console and network activity, not just response codes.
4. **Distribution boundaries.** Inspect the local Windows update, corrupt-trial rollback and restart paths separately from any future release or network rollout. Hosted Supabase and production remain out of scope for this handoff.
