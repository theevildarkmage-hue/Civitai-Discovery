# Functional demonstration and implementation audit

Historical snapshot from 26 November 2026. Use the [current Foundation Preview handoff](foundation-preview-handoff.md) and [pre-GitHub audit](../audits/PRE_GITHUB_AUDIT.md) for current verification, migration, and distribution status. The implementation gaps below describe this earlier checkpoint.

**The signed-in workspace exists and is usable in an isolated browser.** The normal 4.0 sign-in page also completed a real Civitai OAuth code exchange and UserInfo check using the stable v3 public registration. That live session reached the waiting-for-enrollment screen. No Supabase call, Discovery enrollment, private workspace session, or real account write occurred in that live test. To see the workspace without a hosted dependency, the acceptance runner uses the actual built shell, server, session middleware, SQLite, package installer, and app services with test-only provider and Edge fixtures.

## How to reproduce the demonstration

From the development checkout, build the shell, then run:

```powershell
uv run --locked python tests/demo_workspace.py --headed
uv run --locked python tests/demo_workspace.py --tablet
uv run --locked python scripts/verify.py
```

The first command creates a separate visible Chromium window with a synthetic account and five installed packages. It starts on Daily Gallery after exercising the real sign-in and installation workflows. Use the top navigation to open Workspace, App Manager, Settings, Storage, or Diagnostics. Inside App Manager, open Daily Gallery, Time Machine, My Profile, Community, or the independent Field Notes example. Disconnecting the demo does not affect any real account, installation, or data. Its fresh per-run directory is under ignored artifacts. The app's normal launcher does not load test provider code or fixture credentials.

The primary live test is separately reproducible in a disposable loopback installation using `--oauth-development-offline`. Use the actual **Sign in with Civitai** control. The callback remains the exact v3 registration. This explicit preview intentionally has no Edge connection, cannot load an existing vault, and cannot enroll or unlock a new user. Automatic recovery from an unavailable **configured** Development endpoint was instead exercised through the real browser against a protocol fixture.

## Review of every phase against the Master Implementation Playbook

| Phase | Confirmed evidence and disposition | Still unverified, incomplete, or blocked |
|---|---|---|
| P0 Reference and stack | **Local pass.** Pinned v3 stable source, legacy test run and desktop/tablet baselines exist. Stack, licensing, trust, and query experiments are documented. | Legacy baseline was isolated with synthetic identities and data. It is not evidence for hosted parity, actual LAN, or production behavior. |
| P1 Governance | **Local pass.** Clean pseudonymous Git, lockfiles, guards, negative controls, browser smoke, scoped instructions and a CI definition exist. | No hosted CI execution or branch protection, because this is a local-only repository. Do not confuse Python build output with ready distribution. |
| P2 Core shell | **Local browser pass.** Real navigation, tab restore, theme and rating settings, validation, persistence, Safe Mode, local diagnostics and actual report downloads. A second layout uses the same registry. Exact Host/Origin and loopback HTTPS are exercised. | Physical LAN, reverse-proxy deployment and physical tablet remain P9. Crash detection has receipt-level tests, not a validated production upgrade/recovery rehearsal. |
| P3 Identity | **Provider live-verified.** Stable v3 client and callback, live 4.0 browser PKCE exchange, Civitai UserInfo and visible enrollment-pending state. **Enrollment/recovery fixture-verified.** Real protected browser middleware, provider outage, expiry, refresh races, account mismatch, prior-member local access, failed proof non-replay and automatic first-time recovery. Legacy identity SQL also has earlier disposable Postgres evidence. | Live non-production enrollment and session renewal remain **blocked/deferred**. Last recorded Development check found it inactive and its hostname unresolved. Live refresh grant, registered remote HTTPS callback, device and container acceptance not proved. |
| P4 Data | **Local functional.** SQLite, archive coverage, Storage, manual collect/pause/resume, 12/24-hour settings, ten feed checkpoints, integrity and backup/restore/retention work against synthetic listings. Actual SQLite benchmark has a query plan. | Live 4.0 listing completeness, extended recovery/pacing parity and the provider matrix are unverified. The benchmark is one million synthetic rows, not P9 scale or an HTTP measurement. |
| P5 SDK | **Local browser pass within the declarative ADR.** The actual Field Notes and external template install and run, while permission revocation, events, media, scoped settings and job budgets are tested. No arbitrary module JavaScript executes. | This is not a general-purpose code/plugin sandbox. Custom composition is limited to approved declarative blocks. Hosted service coverage is not supplied by this gate. |
| P6 App Manager | **Local package lifecycle works.** Browser installs/approves packages and reviewed releases through real application UI from local archives and signed local catalog fixtures. Integrity, pull staging, consent, rollback and uninstall retention have local coverage. | An actual hosted catalog is **deferred**, including deployment, network cache/Free-plan evidence, and end-to-end owner operation. Public release and real DM handling are not done. Phase was previously labeled passed too broadly. |
| P7 Official apps | **Partial, fixture-driven browser workflows.** Daily Gallery has all five views. Time Machine has per-creator history walks. My Profile has a real dashboard and bounded analysis. Community now has an independently installed functional client in the browser. | Full shipped v3 parity is not achieved. No live social mutations. Community server compatibility has only pinned legacy SQL evidence and fixture client evidence, not a new independently rehearsed deployable 4.0 service. Full hosted Community acceptance remains open. |
| P8 Migration | **Missing.** Existing P4 backups do not migrate v3 data. | Read-only v3 inventory, dry run, transactional import, safe retry, settings/custody mapping, and migration UI must be implemented. |
| P9 Distribution | **Missing.** A local developer wheel and package archives are build products, not native installations or supported distribution. | Windows and Linux installers, Docker persistence, clean-machine and remote access tests, final security/privacy audits and performance gates. |
| P10 Transition | **Missing.** Nothing has shipped or been retired. | Preview, release rehearsal, rollback, compatibility and migration documentation, owner approval, and any eventual separately authorized legacy retirement. |

## v3 comparison and outstanding parity

| v3 workflow | Demonstrated in 4.0 | Incomplete or missing |
|---|---|---|
| Entry and navigation | Public v3 Civitai registration; proper callback and local custody. Provisioned applications are usable through App Manager as independent packages. | v3 launches into the main experience with official tabs. In 4.0 newly enrolled installations start empty until apps are installed. Direct official tabs and reopening the active module after reload are not at v3 parity. |
| Daily/archive | Popular, Followed First, New to You, For You, Emerging; day/half-day, model selection, ratings, detail carousel, stills and video; local seen state; explicit follows/reactions in fixtures. | v3's save-to-Civitai-collection workflow is not implemented. Live account mutation, long-running collection and full archive UI parity remain unverified. |
| Time Machine | Explicit import and prepare, oldest-first walk, video, search, persisted position, refill of one creator without altering another. | 4.0 uses bounded manual preparation instead of the v3 automatic behavior. Full legacy filter/task parity remains unverified. |
| My Profile | Reaction distribution, creator affinity, Worth Following, recent work and bounded model/tag analysis. | Bounded samples and model-version IDs are not a full v3 analytics equivalent. Real account data/import and live follow were not tested. |
| Community | Verified-session gating, feed/paging, display ratings, reports, quota status and explicit recommendation. Browser confirms that hidden-rating artwork reveals no preview or creator name. | No resulting live write or independently revalidated 4.0 server-side policy. Legacy recovery, shared-detail actions, withdrawal/moderation and complete feed/sort/filter parity are not demonstrated. Keep Registry and retired beta proposals disabled. |
| Settings, storage and distribution | Real core settings and storage actions, diagnostics and Safe Mode, independent package approval/install. | No v3 data migration, end-user updater/installers, release transition, or physical-device network acceptance. |

## Review findings and corrections

- **Architecture.** The public OAuth provider and Discovery enrollment are separate outcomes. An opportunistic Edge nonce favors a single sign-in when healthy, but Edge downtime cannot veto a provider OAuth redirect. A fresh nonce and proof are obtained after recovery. The browser gate remains separate from app modules. The Community browser capability is real but still depends on an external server contract for authoritative enrollment and contribution policy.
- **Security.** A pending cookie is not an authorized session and contains no provider material. Prior enrollment is required for offline local access. Explicit Edge denial is not offline permission, expired Civitai auth locks private functionality, and online Community stays unavailable during outages. The demo scripts and mock upstreams are outside the distributed app. Windows protection of the separate vault key still depends on operator-controlled ACLs. Native installer/key-custody checks remain P9.
- **QA.** The heading originally continued to say “Sign in to get started” after Civitai had already accepted sign-in. It now shows the distinct enrollment step. The Community mobile dialog and input were restyled, and the model picker was resized after screenshot review showed clipped text. A cross-test import alias blocked type checking. A build overlapping browser checks temporarily replaced the served index. The visible demo now snapshots the built shell, and the final test gate builds before running browsers. Assertions were retained.
- **End user.** The live preview is intentionally waiting for enrollment and cannot be mistaken for an empty successful app. The fixture demo shows actual navigation and workflows without asking the user to inspect endpoints. The old README incorrectly said installable modules were missing and now describes current scope.

## Browser evidence index

The final `uv run --locked python scripts/verify.py` passed **131 tests**, including **56 browser cases**, with formatting, lint, type, architecture/privacy and shell build checks green. The independent workspace demonstration passed at 1440×900 and 768×1024. The audit gallery contains **105 inspected captures**, including v3 references. The Community `.cadapp` and developer wheel built locally. The runtime wheel was inspected and does not contain the fixture server, demo, or tests.

All screenshots use synthetic identities and content and were taken from the actual built application, not generated mockups. The live provider outcome is recorded as redacted booleans at `artifacts/p3/live-oauth-preview/outcome.json`. No live callback URLs, tokens, usernames, credentials, or private filesystem paths are in the report or screenshot set.

| Browser evidence | Desktop and tablet evidence source |
|---|---|
| Workspace, Settings, Storage, Diagnostics, Safe Mode, installed packages, Field Notes and all official app entry screens | `artifacts/acceptance/screens` |
| First run, verified browser session, first-time waiting and recovered enrollment, prior enrollment outage and provider outage | `artifacts/p3/identity`, `artifacts/p3/separated-auth` |
| Collection and backup lifecycle | `artifacts/p4/storage` |
| SDK, sample registry and player | `artifacts/p5` |
| App Manager and reviewed package | `artifacts/p6` |
| Daily calendar windows, all five views, content controls, filters, artwork detail and actions | `artifacts/p7` per workflow |
| Time Machine history/search/player, My Profile analyses, Community feed/report/hidden review | `artifacts/p7` per app |
| v3 comparison | `artifacts/p0/reference/run-04` desktop/tablet reference workflows |

## External gates

No production change and no remote Git operation. The immediate external prerequisite for live enrollment, Community and live catalog acceptance is an owner-authorized active Development Supabase endpoint. The other open implementation and verification gaps above do not depend on it and should be tracked separately. This audit did not add new product features after the requested freeze.
