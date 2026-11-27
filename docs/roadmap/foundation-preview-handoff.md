# Foundation Preview independent-review handoff

This is a working handoff, not an acceptance declaration. See the [readiness tracker](foundation-preview.md) for the current gate and the [parity register](../V3_FEATURE_PARITY.md) for requirement-level evidence.

## Candidate and evidence

The reviewed migration checkpoint is `e55bfad` (application merge `cccaa59`). It records **80 passed, one partial, no failed, one blocked, and no missing** requirements. D11 still needs a consented live Civitai content-controls read. M07, hosted Supabase, is the approved deferral. The final committed implementation and complete acceptance result will be identified here after verification. Reviewers should not infer acceptance from the existence of this report.

| Gate | Evidence at this checkpoint |
| --- | --- |
| Full regression, architecture and security | The nine-stage run `artifacts/verification/run-q42wopqd` is pending. The post-updater Settings correction passed all nine focused integration tests in `run-owhp2l0a`. The integrated migration passed 14 targeted cases in `run-vf_yl5ti`; 10 separate source-transfer integration cases passed in `run-yeyhtral`. |
| Exact visual regression | All 8 canonical captures from `e55bfad` matched the unchanged references in bounded comparison `run-u1psuua1`. The same captures were inspected at desktop and tablet in both themes and preserved in `artifacts/foundation/visual-e55bfad`. Prior `run-yhmaizbw` had the intermittent 141-pixel dark-desktop carousel-edge discrepancy. |
| Responsive browser behavior | The integrated Storage and Daily Gallery migration drove the real signed-in shell and package on desktop dark and tablet light. Review captures are under `artifacts/foundation/legacy-personal/worktree/artifacts/foundation/legacy-viewing-browser`. The main Gallery cases use production build assets at both resolutions in both themes. |
| Live boundaries | The actual application previously completed Civitai browser OAuth and displayed enrollment pending without contacting Supabase. Local signed-in behavior and service faults use synthetic identities and test-only transports. Neither proves hosted enrollment. The separate D11 helper was driven in Chromium against an intercepted provider redirect to check same-origin form submission, read-only PKCE parameters, no external referrer and callback cookie disposal. That test does not count as the live provider read. |

Verification receipts and screenshots are ignored local artifacts. Use the recorded cases to recreate them on a separate review installation. Do not share personal archive imports or screenshots from a real account.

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
