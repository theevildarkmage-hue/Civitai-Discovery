# P5 — Scoped SDK, media and jobs

Gate: PASSED for the data-only SDK. Hosted Supabase testing remains deferred. The local installer and curated distribution gate belongs to P6.

Two independent packages ran through the same typed manifest. The external template builds outside the monorepo. The alternative shell uses the same registry. Consent binds the approved manifest contents and its exact permissions. Disablement and Safe Mode prevent module access and job execution, while settings are preserved and isolated. The only background job is a bounded filtered archive summary with persistent scheduling receipts and an authorization check. Two jobs are admitted at a time.

The trusted shell renders custom compositions, accessible details and photo/video media. No rendering executes module-authored code or exposes upstream media URLs. The relay validates a narrow Civitai CDN origin, response size, type, binary signature and byte ranges. It uses neither provider tokens nor browser cookies upstream. It denies redirects and enforces global and per-app admission. It rechecks access and display filters after each fetch, before returning bytes. Already delivered bytes cannot be recalled. The native player is stopped and released on close or tab hide. The initial browser test hit the intentional CSP when using a string-polling helper; switched to observing actual browser media events without relaxing CSP.

Defensive tests cover malformed/oversized and executable package rejection, reserved namespaces, unknown permissions, no raw URLs or credential forwarding, authorization before metadata access, live permission/filter revocation in flight, bad ranges/type/oversize, queue and concurrency caps, declarative job restart behavior, cross-app preferences and Safe Mode. Access to arbitrary files, SQL, directly scriptable endpoints, external URLs and online writes is outside the admitted language. Application process isolation is not asserted for arbitrary JS since this runtime never executes it.

Verification: `uv run --locked python scripts/verify.py` passed 59 tests and all checks. The expanded video lifecycle matrix then passed 3 viewport cases. `uv build --no-sources` produced the wheel and source distribution. Nine final Chromium screenshots were visually inspected at 1440×900, 768×1024 and 390×844. The fixture is a generated solid-color WebM. No real media or hosted identity traffic.

Next: P6 prebuilt packages, independent GitHub release installs, review integrity, reversible updates and hosted-catalog test deferral.
