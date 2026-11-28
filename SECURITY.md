# Security

This public source repository is an active Foundation Preview. It is not a stable release or a public service. Report suspected security issues privately to the maintainer using an established channel. Do not include OAuth tokens, private artwork, local folders or account details in public issues, pull requests or logs.

Discovery defaults to loopback, implements Civitai OAuth separately from Discovery membership, and requires explicit approved HTTPS configuration for network access. Hosted Supabase and physical-device network acceptance are not part of this review. See the [threat model](docs/security/threat-model.md) and [independent remediation ledger](docs/audits/INDEPENDENT_AUDIT_REMEDIATION.md).

The staged, commit-message and pre-push checks are local controls and cannot enforce GitHub settings. CI separately scans history with generic checks only. Keep the owner-specific list exclusively in local Git metadata and run the full local history check before a push. No private list is uploaded to Actions. See [contributor privacy setup](CONTRIBUTING.md).
