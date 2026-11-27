# Threat model

Status: P0 boundary model with local Foundation evidence in the [pre-GitHub audit](../audits/PRE_GITHUB_AUDIT.md). This model does not certify hosted Supabase, physical devices, or a public deployment.

| Boundary | Assets / failure | Controls to verify | Gate |
|---|---|---|---|
| Browser to core | Private settings and metadata, local session, DNS rebinding, unrelated origins | Exact Host/origin policy, gated private routes, cookie lifetime and CSRF defense, loopback default, opt-in HTTPS LAN | P2–3 |
| Core to Civitai | OAuth grants, identity confusion, accidental writes | Exact registered callback, session-bound single-use state, S256 challenge, serialized refresh, no unsafe remote fallback, no replay of failed social writes | P3 |
| Core to Supabase | Forged account claims, unauthorized enrollment/writes | Independently verified nonce-bearing identity proof; audience/time/signature/nonce checks; server-side row policies, quotas and revocation; denial never treated as outage | P3/P7 |
| Core storage | Credential exposure, cross-account mixing, lost or corrupted schema | Protected vault, account guard, transactional migration, bounded writes, consistent manual backups, no credentials in ordinary export | P3–4/P8 |
| Installed modules | Authority escalation, private media exposure, availability | Deny-by-default scoped capabilities; prefiltered metadata; no filesystem, SQL, raw credentials, host execution or unrestricted egress; runtime-bound identity and quotas | P5 |
| Outbound network | Private endpoint access, token leakage | Fixed provider routing and egress allowlists, address and redirect validation, cancellation, response and retry budgets | P4–6 |
| Package/update channel | Arbitrary installer execution, archive escape, compromised release, data loss | Prebuilt data-only artifacts and pinned review digest; strict archive/manifest validation; atomic transitions; compatibility and data recovery | P6/P9 |
| Audit/evidence | Secrets and personal paths in outputs | Local bounded redacted diagnostics, sanitized fixtures, test artifacts ignored, privacy scanning and pseudonymous commits | P1/P9 |

The legacy provider implementation uses an exact fixed loopback redirect, PKCE S256 and state. An identity-only signed grant bound to a service challenge is distinct from the local OAuth API grant. Remote browsers send loopback callbacks to themselves, not the host. The provider source supports the legacy flow but is not live evidence for arbitrary LAN/Docker redirect registration. Resolve with supported registration and approved staging validation in P3. Never reuse the legacy unauthenticated LAN settings policy. Do not treat official modules as trusted core or the client's own assertions as proof. [Civitai token implementation at the legacy audited revision](https://github.com/civitai/civitai/blob/80dd715d75e519acb9c53343ec7550f1d4cb2297/apps/auth/src/routes/api/auth/oauth/token/%2Bserver.ts) [Native-app OAuth](https://www.rfc-editor.org/rfc/rfc8252)
