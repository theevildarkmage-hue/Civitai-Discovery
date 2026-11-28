# Foundation Stabilization findings ledger

Goal 1 is in progress. This ledger does not supersede the audits, the phase ledger, or earlier evidence receipts. Audits were performed at `c56ff76` (ChatGPT source review) and `fea7e52` (Claude independent execution). Remediation starts at `c1f741b`. Raw audit files and verification outputs are retained locally, not published.

Use separate evidence scopes: source inspection, local integration, built browser with synthetic services, independently executed audit, previously reported live, hosted CI, and unverified. Only final-commit hosted runs count toward the three-run gate. Hosted CI tests use fixtures and do not establish hosted Supabase authority.

## Gate A

| Finding | Acceptance | State and evidence |
|---|---|---|
| Claude R-01 | Three consecutive full runs on Ubuntu and Windows at one final commit. Both platforms remain independently visible, with build and advisory stages. | Open. One full green workflow at the pre-remediation baseline [46094039576](https://github.com/theevildarkmage-hue/Civitai-Discovery/actions/runs/46094039576). |
| ChatGPT A01 | Mypy accepts native launcher flags on both platform targets. Native startup and cleanup semantics unchanged. | Already fixed at `e963f17`, verified on both runners at `c1f741b` using `test_core_update_launcher.py`. Final gate still open. |
| ChatGPT A09 | Keep independent CI results, no fail-fast cancellation or weakened verification. | Matrix fail-fast disabled at `12bb6ad`. Final gate still open. |
| PA-01 | 150 style-matching creators remain available in For You and Emerging across three passes, with zero pending after preparation. Larger model batches make progress without refetching confirmed evidence on restart. Preserve scoped ranking and ordering. | Reproduced at `c1f741b`: 96 passed and 150 failed at the local lookup limit. Candidate passed both independent audit cases and 23 repository integration/browser cases. Inspected desktop dark and tablet light captures. Pinned v3 `server.py:day_view_order` ranks the entire authorized set using the actually displayed covers. The fix preserves ranking and separates local batch size from the provider budget. Final gate pending. |
| SH-01 | Known expired session sign-out clears its owner grant and stops collection. Unknown/forged cookies cannot clear another owner's grant. Test with fixture time and provider, including expired/pending/valid states. | Reproduced on the unmodified identity path. The same auditor test passes after the fix. The 25-case fixture suite covers available and unavailable revocation, displaced/forged/current/pending sessions, CSRF, provider-denial handling and the actual sign-out UI. Expired cookies still cannot authorize reads or mutations. If the browser no longer presents a cookie, this endpoint cannot identify its owner. Pinned v3 `discovery/oauth.py` also does not make local sign-out depend on remote success. Final gate pending. |
| DP-01 | Unhandled provider/worker fault cannot silently stop background work. Observe sanitized liveness, subsequent successful work and orderly shutdown. | Two baseline reproductions failed. Oversized nesting now schedules a retry without marking the feed complete. The worker survives an unexpected fixture fault, records only a fixed diagnostic code and resumes after bounded backoff. The capture API reports liveness and refuses to queue work after a worker exit. 27 targeted cases passed, with desktop dark and tablet light captures inspected. The final 8 capture cases were rerun after adding stopped-worker admission. Final gate pending. |
| PA-02 | Resolve authorized 12,240- and 30,000-artwork scopes with bounded automatic continuation and no repeated eviction. Keep unknown tags fail-closed across restart, owner and filter changes. | Independent replay failed before the fix and passed afterward. Both scale fixtures now finish from one request, make exactly one check per artwork, and retain evidence through restart. Nine integration cases verify owner, migration, TTL and in-flight retirement. Five built-browser cases passed, including one-click continuation over the old 240-item limit. Inspected desktop and tablet captures. No live load was run. Intentional fail-closed difference from v3 is retained in ADR-0010. Final gate pending. |
| AR-12 | Clearly label historical evidence and tie new proof to exact SHA and source delta. | Open. |
| PB-01 | Distinguish fixture Community behavior from live hosted authority before counting parity. | Open. |
| PA-06 | Reconcile all 82 rows with individual evidence, including relevant unsupported claims and intentional differences. | Open. |
| ChatGPT A03 | Compare fresh captures to all eight original baselines without replacing them. Report intermittent raster evidence and independent reproducibility separately. | Open. |
| ChatGPT A08 | Preserve separately authorized hosted, native, LAN, transition and scale gates. Review R01–R33. | Open for reconciliation. |

## Gate B intake

| Findings | Acceptance | Intake state |
|---|---|---|
| PV-05 | Isolated source-only reproducible build excludes planted untracked or ignored runtime state. Inspect exact wheel and sdist entries and notices. | Independent isolated replay found all three planted files in both baseline archives. The reviewed Python inventory and generated Vite manifest now determine the archive contents. The same build excluded five canaries, including unlisted Python and plausible hashed JavaScript, and verified exact payloads and inherited notices. Editable installation still worked. Two repository packaging regressions passed locally. Final gate pending. |
| AR-03, SP-05 | Fifteen-permission manifest installs and enables with exact grant. Reject a subset or superset. | Reproduced the installation/enable mismatch in source and both browser viewports. One ceiling now governs both contract fields without changing exact-grant validation. 19 package and module tests passed. Browser verification rejected missing, extra and substituted grants and rendered the exactly approved package at both widths. Visual captures inspected. Final gate pending. |
| AR-02, SP-01 | Reserve privileged official provenance. Equivalent allowed manifests work under different IDs and untrusted lookalikes cannot acquire core authority. | Open |
| DP-03, SH-04 | Corrupt auxiliary stores and boot receipts enter explicit safe recovery. Retain source bytes. Corrupt archive remains restorable with authorization. | Open |
| SH-03 | All new private routes/methods fail closed without classification. Verify inventory and negative control. | The anonymous route inventory and three deliberately unclassified handlers now pass. The regression failed against the old list. Only the explicit public method/path pairs and actual read-only static mount bypass authentication. Authenticated paths retain the original per-handler authority checks. 27 route, identity, settings and built-browser cases passed. Final gate pending. |
| PB-02, PB-03, SH-06 | Validate fixture wire distinctions for denial, rate limits, quota and outage. Preserve consent, idempotency and no write replay. | Open |
| L-01 | A delayed settings read can neither overwrite a permitted edit nor allow misleading success. | Both viewport regressions failed against the old implementation. The shell now marks the read visibly, locks edits while loading or saving and restores editing only after a verified settings snapshot. Twelve settings and capture cases passed. The five settings cases ran again after the loading message moved above the fold. Inspected desktop and tablet captures. Final gate pending. |
| L-02 | Verify responsive toolbar, keyboard, focus and target sizing. | Open, some toolbar fixes predate intake. |
| SP-04, DP-08 | Recover owned abandoned staging after termination without removing live work or user backups. | Open |
| PV-01–03, PV-06–12, PV-14, PV-16, ChatGPT A04 | Match synthetic privacy variants, historical paths and refs. Redact errors. Keep the private denylist out of hosted CI and all published objects. Separate owner-controlled repository settings. | Open |
| PV-04 | Remove unnecessary current header metadata, preserve decoded pixels and repin the hash without rewriting history. | Owner approved removal from the current tree. Removed only the ancillary provenance chunk. The before and after decoded RGBA bytes matched exactly at 2172 × 724. The pinned hash and structural check reject ancillary chunks, bad checksums and trailing bytes. 36 privacy and architecture cases and the local history scan passed. The old blob remains in history by design. Final visual gate pending. |
| PV-15 | Keep current authorized asset and document branding decision separately. | Owner decision if branding changes are needed |
| SP-02, SP-03, ChatGPT A06 | Repacking cannot bypass known security revocation. Persist it before accepting, and test write failure and lost receipt/restart. | Open |
| ChatGPT A05 | Reproduce controlled job selection/replacement before claiming a stale-generation defect. Stale receipts must not affect a new package generation. | Unverified hypothesis |
| SH-02, SH-05, SH-08, SH-09 | Verify bounded browser flows, replay exclusion, cleanup of rejected grants, safe TLS/validation responses. | Open for reconciliation |
| SH-07 | Establish provider ownership and intended OAuth access-token routing from public first-party sources before considering any change. No live token probe. | First-party evidence supports retaining the existing fixed API host and separate OAuth issuer. See below. No account or production access. |
| PA-04, PA-05, PA-07–09, SP-13, PB-05 | Map available mutation evidence to requirements, add meaningful negative controls and distinguish equivalent or unreachable cases. | Open |

## Gate C tracking

| Findings | Next evidence / approval |
|---|---|
| DP-02, DP-10, DP-11 | Same-corpus gallery/nav/overview and Time Machine measurements with realistic row widths. Large-scale and low-memory gates remain separate. |
| DP-04, DP-05, DP-06, DP-13, DP-14 | Catch-up or explicit gaps after downtime, pause/resume, malformed records without false complete coverage, clock rollback and bounded disk-full behavior. |
| DP-07 | Shared fixture pacing across consumers, including a shared 429 cooldown and interactive fairness. No live load test. |
| DP-S1, DP-S2, DP-S3 | Fixture counts and documented budget assumptions, conditional reads, notice pacing and authority preservation. No hosted calls. |
| PA-03 | Compare Emerging against the pinned v3 oracle and distinguish approved differences from defects. |
| SP-06–10 | Assess health rollback, rotation, same-user trust and durable provenance. Preserve native release and migration approval boundaries. |
| AR-10, AR-11, DP-09 | Owner decisions for official package availability and manual multi-store backup scope. |
| AR-01, AR-04–09, ChatGPT A02, A07, A10 | Current data-only contracts are not the final architecture. Goal 2 implementation and broader runtime remain out of scope. Improve Goal 1 boundary assurance without expanding extension authority. |
| SP-11, SP-12, SP-14–16, AR-13–19, DP-12, DP-15–17, PB-04, PB-06–08, PA-10, PV-13, PV-17–18 | Reconcile each informational item with local evidence, classify hypotheses distinctly and track unresolved gates. Do not infer findings from IDs alone. |

## SH-07 provider trust boundary

Civitai identifies `civitai.red` as its own separately registered service domain. Its MCP implementation uses it as the default for authenticated REST and tRPC calls. Its official CLI specifically documents selecting that domain for a workflow that accepts OAuth access tokens. These sources support the intended recipient, not blanket authorization for every OAuth client or endpoint. Civitai's developer guide separately identifies `auth.civitai.com` as the issuer and documents site API/tRPC bearer use. [Civitai domain documentation](https://github.com/civitai/civitai/blob/main/docs/auth/auth-login-simplification.md) · [Civitai MCP implementation documentation](https://github.com/civitai/civitai-mcp-server/blob/main/README.md) · [Civitai CLI](https://github.com/civitai/cli/blob/main/README.md) · [Civitai OAuth guide](https://github.com/civitai/civitai/blob/main/docs/auth/oauth-developer-docs.md)

Retain the current fixed hosts, TLS, no redirects, and per-capability broker checks. Do not add an alternate destination on denial, infer broader v4 scopes or pass Civitai credentials to media relays or Supabase. This is provider-source evidence, not a live probe of Discovery's scopes.
