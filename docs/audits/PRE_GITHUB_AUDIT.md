# Foundation Preview pre-GitHub audit

Audit date **November 27, 2026**. Local development and review only. This report does not authorize a remote, a push, publication, production access or hosted Supabase testing.

## Decision and evidence

The consented D11 provider check passed. The parity register has **81 passed, zero partial, zero failed, zero unimplemented, and one approved deferral** (M07, hosted Supabase).

The locally signed-off implementation is **`7f6bf50f9c6fbf1491780e865833e91e070985e9`**. Verification receipt `artifacts/verification/run-3ptmeusx` passed all nine stages, including **502 tests**. The same production build matched **all eight original visual references byte for byte** in `artifacts/verification/run-_0cvqqab`. Documentation commits that record this outcome do not change the tested implementation or harness.

The first visual comparison `run-1t9k13zv` found 22–24 edge pixels per affected dark desktop and dark/light tablet image, with up to 10 levels in individual RGB channels. All those captures are preserved under `artifacts/pre-github-audit/canonical-first`. The original browser cases repeated in isolation in `run-2jl1ceph`, `run-fkto2pod` and `run-zdcmc3of`. The matching synthetic Gallery and account screens were visually inspected at desktop and tablet sizes in both themes and preserved in `artifacts/pre-github-audit/visual-exact`. No renderer flags, references, tolerance, comparison or app assets changed. Intermittent Chromium edge rasterization remains a repeatability limitation, not a waived comparison.

## Findings

| ID | Severity | Finding | Remediation or disposition |
|---|---|---|---|
| F01 | Medium | The existing ignore and tracked privacy rules did not explicitly protect ordinary text logs, network captures, protected state and key files in custom data roots. An unapproved binary was blocked, but that was not sufficient for text files. | Added explicit artifact ignore and tracked/staged rejection rules for runtime stores, SQLite sidecars, control caches, key and package files, logs and network captures. A staged add forced past ignore rules is still rejected. Added negative cases, including escaped Windows paths. |
| F02 | Medium | The pre-commit check accepted any noreply-shaped effective Git identity, including a global fallback or an environment override. | Require explicit repo-local identity and matching author and committer in the pre-commit check. Reject a denylisted name or address and emit only categories. One local hook remains configured. No historical commits were amended or rewritten. |
| F03 | Low | The historical functional audit and phase table gave older states for migration, app parity and Windows packaging. | Label the historical snapshot, update the phase evidence without passing P3, P4, P6 or P7–P10 unnecessarily, and link current status, handoff and this report from the README. |
| F04 | Medium for public distribution | No new v4 outbound license has been declared. The retained legacy MIT notice is not a license declaration for the entire repository. A complete native distribution notice bundle belongs to P9. | Preserved legacy notices and inspected wheel notice inclusion. Corrected the notice for Pillow's optional Windows runtime use. A public repository or released binary needs the owner's publication and outbound licensing decisions. No license was selected on the owner's behalf. |
| F05 | Low, residual assurance | The owner-provided exact identity denylist is not configured. The available global address and display name were compared privately. The latter also occurs as an ordinary word, so substring hits are not identity disclosures. | Checked exact addresses, structured bylines, filesystem paths and commit identities without printing matches. This does not prove absence of unprovided names, aliases or identifiers. For additional assurance before public publication, configure an exact local denylist using [the local setup guide](../../CONTRIBUTING.md), not in chat or Git. |

## D11 — live content controls

The operator opened the disposable loopback page and approved the minimal read-only Civitai grant. The helper used the pinned public OAuth registration, checked the bearer owner, retrieved the real payload through the core read gateway, and validated the required Hidden Users, Hidden Images and Hidden Tags collections. The validation also requires both blocked-user collections and checks optional implicit image exclusions. This verifies the provider contract, not that the account had a nonempty list in all three categories. The only live result retained in the audit is the redacted terminal receipt.

```json
{"liveRead":true,"normalizedCurrentMirror":true,"retainedAfterInjectedFailure":true}
```

The raw payload and access grant were not saved as audit evidence. The owner-bound mirror was in a disposable directory that the check removed. No Civitai preference was changed, no Supabase endpoint was called, and no account data or screenshot was recorded. Failure was deliberately injected locally after the real read, not presented as an actual Civitai outage.

The pinned v3 code calls the same read procedure. It preserves direct image exclusions, tag-derived and unknown causes, hidden and blocked users, and the last usable mirror on recovery failure. V4 reuses a single normalized audience before projecting metadata or serving media. It keeps the three toggles independent while never relaxing unknown or out-of-rating exclusions; malformed or incomplete input cannot replace a valid mirror. Unlike v3's shared legacy store, the v4 record and persisted tag evidence require the same verified owner and generation.

Pinned v3 regressions for default compatibility, mirror recovery and Community filter toggles passed under the bounded supervisor. The 61-case focused stage `run-2rnq__nh` checked saved policy after reopening, owner isolation, all three switches, loss of eligibility before delivery, Daily Gallery, Time Machine, My Profile and Community, and module lifecycle and local HTTPS. The content-policy regression asserts private file creation when run on POSIX. A separate Windows ACL probe opened a synthetic mirror in a private temporary directory and found no broad read grant. Windows custom data roots still inherit their operator-controlled directory ACL.

## Architecture, security and maintainability

| Boundary reviewed | Source and behavioral evidence |
|---|---|
| Core authority and module lifecycle | `main.py`, `modules.py`, `module_contracts.py`, `app_packages.py` and the shell registry implement data-only manifests and capability-scoped execution. The test suite exercises zero optional apps, enable/disable, navigation, package replacement and removal. Module manifests cannot issue SQL, read credentials or execute a supplied script. |
| Shared cards, media and history | Gallery, History and Community configure the SDK artwork card, viewer, reactions, follow controls and video lifecycle. Viewing history persists through owner-scoped core services. Media and account actions resolve an allowed current target and recheck rights before delivery or mutation. Architecture tests detect duplicated card or player ownership and invalid dependency directions. |
| Identity and network | `identity_http.py`, `identity_transport.py`, `vault.py`, network policy and HTTP middleware separate OAuth, enrollment, sessions and explicit writes. The source uses PKCE/state, protected cookies, authenticated encryption with a separate key and strict Host/origin policy. Core binds to loopback by default. Remote TLS is opt-in, no forwarded client identity is trusted, and the HTTPS browser acceptance exercised an unauthorized peer. Actual remote callback registration and physical LAN are not verified. |
| Network, SQLite and package trust | Inspect the content, social, archive, media and signed catalog adapters for bounded/fixed requests and retry, owner checks, parameterized reads, transactions and bounded responses. Package acceptance is data-only with a bounded single manifest, checksum, consent and signed catalog verification. Core updater signature validation, trial and rollback were independently exercised on two local Windows artifacts. |
| Dependency direction and hygiene | The Python dependency graph checked 89 modules and 318 module-scope edges with no runtime cycle. The apparent reciprocal edges for gallery and recommendation jobs are type-checking imports. A local TypeScript static relative-import scan checked 54 files and 116 edges with no cycle. The production bundle, scoped modules and focused browser regressions complement the static checks. This does not prove the absence of every unused line. |

The pinned base Python, optional Windows Python, current Python development environment and npm advisory scans reported no known advisories in their checked sets at scan time. Runtime notice metadata was reviewed and the inspected prior local wheel included the v3 MIT notice and no private state. The prior one-million-row synthetic SQLite measurement used the expected time index (warm p95 2.321 ms). That is a database-only measurement, not the playbook's P9 end-to-end or 10-million-row performance gate.

## Privacy and local Git

The post-remediation scan covered **3,975 local Git objects**, including 164 commits, 1,785 trees and 2,026 blobs at the tested commit. It included unreachable objects as well as refs and reflog reachability. All commit identity fields matched noreply form. The three non-noreply address candidates used reserved fixture domains and the token-shaped candidate had a repeated synthetic payload. None was reachable from refs or reflogs. The only tracked binary is the hash-approved header artwork. No confirmed credentials, private runtime files, absolute owner filesystem paths, or personal addresses were found in checked tracked data or reachable history.

The filesystem pass classified about 79,000 local files, scanned readable text and inventoried binary types. Ignored test artifacts and dependency copies contain local paths, generated databases and similar review data and must not be shared. The specific credential-shaped text hits examined in ignored material came from a pinned synthetic OAuth case, dependency examples, and private-key parser or documentation markers. Captures approved for this handoff were visually reviewed synthetic scenarios. The inventory does not certify every pixel or record in ignored binaries, nested archive payloads, or external browser/user directories. None of those files is part of the initial source publication candidate. Root Git object integrity reported no errors, and the repository has no remote.

## Independent review and authorization boundary

1. Start from the exact tested commit and [the handoff](../roadmap/foundation-preview-handoff.md). Use the checked-in locked build commands and the disposable browser workspace demo in [local development](../../CONTRIBUTING.md).
2. Recheck the [layer map](../CORE_MODULE_BOUNDARIES.md), scope changes after a module is disabled or replaced, owner and content filter transitions, credential storage, package integrity and browser visual workflows.
3. Preserve the original visual baselines. Keep receipt data, checkout tooling bundles, v3 reference materials and native package output local and out of any upload.
4. Live hosted enrollment/catalog/Community, sustained provider collection, remote OAuth and devices, full platform distribution and performance, public licensing and any release or v3 transition remain separate decisions. **Do not configure or push a remote until the owner explicitly authorizes it.**
