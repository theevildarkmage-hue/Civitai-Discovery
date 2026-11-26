# P3 — Identity checkpoint and live gate

Hosted Supabase acceptance is deferred by the owner. Actual 4.0 browser Civitai sign-in is live-verified independently of Discovery enrollment. On an unavailable configured Edge, first-time users get a clear waiting state and the browser retries with bounded backoff, then uses fresh provider confirmation. Previously enrolled users keep authorized local access while valid Civitai auth is available. These enrollment and outage paths were verified with fixtures. The workspace remains locked for first-time pending users.

## Locally verified

Preserved V3 stable numeric identity, exact OAuth redirects, one-use browser-bound state, PKCE S256, protected refresh/device renewal, idempotent re-enrollment and explicit revocation. The Edge receives only a signed identity assertion and device proof, or its own Discovery credentials. It never receives a Civitai API/refresh grant. The app requires verified Civitai auth for private routes. A verified session may use local capabilities during an Edge outage; first enrollment and online actions do not fall back to local claims. Explicit denial invalidates browser sessions. The real CLI has no simulated identity switch.

| Evidence | Result |
|---|---|
| uv run --locked python scripts/verify.py | Exit 0. 32 tests, none skipped. Build, formats, lint, mypy, TypeScript, privacy and dependency boundary checks. |
| uv build --no-sources and wheel inspection | Exit 0. Wheel contains built browser assets, runtime identity and legacy attribution, excludes tests. |
| npm audit --audit-level=high and uv run --locked pip-audit --local --skip-editable | Exit 0, no known dependency findings. The local editable package is outside the Python audit scope. |
| Pinned legacy tests/public_enrollment_postgres.py against an attested disposable native PostgreSQL cluster | Exit 0, six public stable enrollment/authorization cases passed. |
| Pinned legacy scripts/validate-postgres.py --repeats 1 --identity-sessions with installed native tools | Exit 0. Community SQL, Edge/native SQL, identity session ACL and replay, native signed exchange. Verified atomic rollback and history, and owned cluster stopped. |
| Pinned legacy Node test community_identity_session.mjs with --experimental-transform-types | Exit 0, 37 signed contract checks, no hosted requests. |

The broader historical release/private-beta HTTP rehearsal failed its retired invitation-only expectation after its SQL and SQL-backed Edge steps passed. It was not waived or modified. Public enrollment is the approved 4.0 contract, validated separately with exact stable public policy. Keep the failure as reference evidence under artifacts/p3/postgres/native-rehearsal. Applicable identity rehearsal is under artifacts/p3/postgres/identity-sql. No hosted writes or requests were needed for these database checks.

Chromium captured 12 images under artifacts/p3/identity. Inspected sign-in, verified workspace, Supabase outage with local fallback, and Civitai outage that locks private features at desktop 1440×900, tablet 768×1024 and mobile 390×844. Tablet used a separate Chromium process over a real HTTPS socket with a disposable certificate. Upstream provider and Edge traffic were intercepted. Verified recorded ephemeral sessions never appear in browser JS storage, exact state/redirect, cookie attributes, responsive fit, local outage retry, and sign-out. The initial mobile header broke the wordmark, and the outage notice was too easy to miss in the footer. Corrected both, reran and re-inspected. No unexplained browser errors.

## Blocker and exact resume action

The owner authorized interactive testing with their signed-in Civitai account and Development Supabase. The pinned Development project is distinct from Production. A read-only Management API check reports `INACTIVE`, the hostname returns NXDOMAIN on two independent resolvers, and no separate branch was listed under Development. No account consent, hosted writes, or billing changes were performed. The available credential could check project status but not the organization's plan.

1. Resume the existing Development project in Supabase or identify the active non-production branch endpoint if it has moved. Retry the identity challenge against that endpoint and verify that it matches the configured OAuth audience before opening the interactive Civitai flow. The legacy registration and fixed localhost callback are already documented. Do not request tokens, client secrets, or a Supabase service-role credential in chat. Do not revoke the provider grant in the live test when the same user and OAuth client are shared with an existing installation. Revocation remains covered in synthetic tests.
2. Follow [identity setup](../operations/identity.md) using a fresh data directory and separately protected vault key. Run the consent/return/reconnect/logout test and a browser on a second device via a registered HTTPS callback. If Civitai cannot register that redirect, record the provider result and ask the owner to resolve the remote-auth constraint. Do not swap in an insecure fallback.
3. Record sanitized live outcomes and continue regression, documentation and commit for P3. Then begin P4. The suite already validates behavior with known synthetic IDs, but is not live OAuth or hosted Edge evidence. P9 still owns the Docker persistence and package matrix.

## Provider-only follow-up

The actual 4.0 sign-in button used the stable v3 client registration and loopback callback in the already signed-in browser. The bound authorization-code exchange completed and UserInfo was verified. The browser showed “Waiting for Discovery enrollment”. No Supabase call or identity vault write occurred. The sanitized receipt is `artifacts/p3/live-oauth-preview/outcome.json`. The browser fixture matrix separately exercised automatic retry, a new challenge, fresh Civitai confirmation and verified workspace at 1440, 768 and 390. See [functional audit](functional-audit.md).

In the signed-in browser, verified the registered localhost redirect, PKCE code redemption, returned ID assertion and successful Civitai UserInfo for a positive numeric account ID. Neither tokens nor personal identifiers were recorded. Zero Supabase calls, and no provider grant revocation. A separate request including offline_access also returned an access token and ID assertion but no refresh grant. Runtime now requests explicit openid and offline_access and treats an access-only grant as valid only until its normal expiry, then requires fresh sign-in. Serialized rotating refresh remains covered by fixtures. Remote registered HTTPS callback and live Supabase enrollment remain separate untested gates.
