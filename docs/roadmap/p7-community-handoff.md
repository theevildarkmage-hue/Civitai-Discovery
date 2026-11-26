# P7 Community handoff

Community is the next official app. It is not yet packaged or locally accepted. The hosted Development identity and Community acceptance gate remains deferred at the owner's direction. The last documented Development check reported the project inactive and its hostname unresolved. No new hosted check or deployment was attempted. See [P3 identity checkpoint](p3-report.md).

The clean repository has a core identity client and the separate catalog Edge function. It does not contain Community Edge source, Community migrations or a Community module. Use the pinned legacy reference as read-only evidence and carry over only code and policies that satisfy the public 4.0 contract. Do not deploy or activate Registry, retired invitation-only beta policy, or other unapproved proposals.

| Acceptance area | Pinned legacy starting evidence | Required 4.0 boundary |
|---|---|---|
| Verified enrollment and reconnect | `community_identity_session.mjs`, `public_enrollment_postgres.py`, `community_reconnect_browser.py` | Core owns enrollment and protected credentials. Only verified, current membership can access Community. Distinguish signed out, reconnect required, unavailable, and explicitly denied. |
| Shared recommendations and eligibility | `community_accepted_feed.py`, `community_rating_eligibility.mjs`, `community_rating_submission.py` | Server owns acceptance and rating rules. Use a typed, minimal screen payload and reuse the existing shell rating/media boundaries, excluding unknown and disallowed items before inclusion and delivery. |
| Submission, reporting and quotas | `community_postgres.py`, `community_reporting_browser.py`, `owner_quota_postgres.py` and the submission-idempotency migration | Explicit intent through the broker. Validate the current identity, target and eligibility on the server. Assert quota boundaries, idempotent submission, report handling and atomic rollback in disposable Postgres. |
| Public access policy | `community_access_policy_postgres.py`, `community_auth_security.py`, `community_read_policy_browser.py` | Reconcile legacy Edge, migration and production-policy differences against the approved public contract. Keep tokens, service-role access and raw database rows out of the app and browser. |

Start with the public-policy matrix and typed capability, then port the minimal Edge and database contracts and validate against fixture identities and a disposable Postgres cluster. Build the independent app only through the SDK and run browser tests at desktop, tablet and phone widths. Keep all of this local while hosted testing is deferred.

For hosted acceptance, wait for explicit re-enablement and an active, confirmed non-production endpoint with the expected OAuth audience. Test enrollment and reconnect first, then permitted read, submission, report and quota workflows with authorized disposable data. Record sanitized outcomes and rerun the full verifier before closing P7. Production is out of scope.
