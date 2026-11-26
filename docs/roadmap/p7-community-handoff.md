# P7 Community handoff

Community is packaged and browser-exercised as an independent client against simulated upstreams. Server acceptance remains open. Hosted Development testing remains deferred. Its last recorded check reported an inactive project and an unresolved hostname. See [P3 identity checkpoint](p3-report.md).

The repository has a core identity client, a Community module and broker, and a separate catalog Edge function. It does not contain a reviewed deployable Community Edge service and compatible migrations. Use the pinned reference as read-only evidence and reuse only policies that satisfy the approved public contract. Do not activate Registry or retired beta features.

| Acceptance area | Pinned legacy starting evidence | Required 4.0 boundary |
|---|---|---|
| Verified enrollment and reconnect | `community_identity_session.mjs`, `public_enrollment_postgres.py`, `community_reconnect_browser.py` | Core owns enrollment and protected credentials. Only verified, current membership can access Community. Distinguish signed out, reconnect required, unavailable, and explicitly denied. |
| Shared recommendations and eligibility | `community_accepted_feed.py`, `community_rating_eligibility.mjs`, `community_rating_submission.py` | Server owns acceptance and rating rules. Use a typed, minimal screen payload and reuse the existing shell rating/media boundaries, excluding unknown and disallowed items before inclusion and delivery. |
| Submission, reporting and quotas | `community_postgres.py`, `community_reporting_browser.py`, `owner_quota_postgres.py` and the submission-idempotency migration | Explicit intent through the broker. Validate the current identity, target and eligibility on the server. Assert quota boundaries, idempotent submission, report handling and atomic rollback in disposable Postgres. |
| Public access policy | `community_access_policy_postgres.py`, `community_auth_security.py`, `community_read_policy_browser.py` | Reconcile legacy Edge, migration and production-policy differences against the approved public contract. Keep tokens, service-role access and raw database rows out of the app and browser. |

The typed capability and independent package are implemented. Chromium verified feed, paging, reports, and hidden-rating submission. Next reconcile and test the authoritative Edge and database contracts against fixture identities and disposable Postgres. Keep it local while hosted testing is deferred. The [functional audit](functional-audit.md) lists further client parity gaps.

For hosted acceptance, wait for explicit re-enablement and an active, confirmed non-production endpoint with the expected OAuth audience. Test enrollment and reconnect first, then permitted read, submission, report and quota workflows with authorized disposable data. Record sanitized outcomes and rerun the full verifier before closing P7. Production is out of scope.
