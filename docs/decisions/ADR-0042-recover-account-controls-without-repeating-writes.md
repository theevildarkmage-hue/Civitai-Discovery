# ADR-0042 — Recover account controls without repeating writes

Status: accepted for local browser and authorization behavior.

Pinned v3 distinguishes temporary Civitai renewal from an expired or switched account. An open card stays in place while its granted actions are checked. An uncertain mutation is not executed again as part of recovery.

Core distinguishes a temporary verification failure only when the incoming HTTP-only cookie matches a previously verified, unexpired local association. Protected actions still return HTTP 401. Requests without a matching association get the ordinary rejection and do not get a diagnostic about someone else's grant. The browser's existing reading scope is an account-change hint, not a capability. Core checks it against the authenticated owner before an action and continues to use the module's existing approval, target, policy and fresh provider-grant validation.

The trusted shell classifies the temporary response and coalesces in-flight same-owner bootstrap reads. The SDK is given a read-only recovery operation and may retry after 1, 2, 4, 8, 15, 30 and 60 seconds. It temporarily locks the affected control, checks that the selected work and account still own the result, and never has a mutation callback in the retry path. The existing explicit read after an ambiguous write is unchanged. Recovered controls require a new user decision for any subsequent write.

The isolated built browser coverage includes actual PKCE and an expired synthetic grant, desktop and tablet dialog/inline/Profile controls, a failed status read, terminal account mismatch, and a departed drawer. It cannot prove that Civitai's live default client returns a rotating grant or establish hosted Supabase behavior.
