# Civitai Discovery

Read the implementation playbook, phase ledger, traceability, current ADRs and applicable scoped instructions before changing code. Follow phase order and use the playbook's verification loop. Preserve unrelated work. Legacy source is read-only and production services are out of bounds.

Use synthetic accounts and media, disposable data and explicitly allowed fixture endpoints. Keep generated artifacts, private paths, credentials and identifiable evidence out of Git. Record actual test results and visually inspect browser evidence before passing a phase. Use only repository-scoped pseudonymous Git identity. Local commits only unless explicitly authorized.

Update the ledger and traceability with implementation locations, regression IDs, results, evidence and exact resume actions. Do not copy the old server or expose core internals to module code.

Hosted Supabase acceptance is deferred. Use only local fixtures for Community until the owner explicitly resumes hosted testing. The [phase ledger](docs/roadmap/phase-ledger.md) records the current gate and links to the next work.

## Permanent engineering execution

- Keep a runnable application at every checkpoint. Code, compilation, endpoint responses, mock results and generated docs are not substitutes for working browser workflows.
- Before changing or troubleshooting behavior shared by v3, inspect its working source, docs, regressions and historical fixes. Preserve proven behavior unless an approved constraint requires a documented departure.
- Treat [the v3 feature parity register](docs/V3_FEATURE_PARITY.md) as a mandatory input for overlapping behavior. Read the affected rows, inspect their pinned source and regression references, and update dispositions, tests, and browser evidence before closing a change. Record intentional differences only with an approved requirement or ADR. Keep parity open while any applicable row remains unverified.
- Follow [the three-layer ownership map](docs/CORE_MODULE_BOUNDARIES.md). Core owns authority, eligibility and persisted viewing history. The shared SDK owns artwork cards, playback, details and account controls. Modules configure them rather than rendering their own copies. Extend the shared capability and its boundary tests before introducing overlapping module behavior.
- Revalidate account, selection and ordered local content before restoring a saved position. A reading bookmark is presentation state, not authority or a viewing event. Do not persist provider credentials or gallery tickets in browser state.
- Keep Community's return position in document memory. An active receipt requires a current member and policy check. An expired receipt cannot extend media, reporting or recommendation authority. Rebuild only through current foreground cursors.
- Keep gallery preferences in the core's approved module namespace. Check saved preferences before the first projection, preserve input edited while loading, and retire displaced reads before they can paint stale state.
- Initialize the workspace only after current session and preferences are known. Safe Mode and approved app scope take precedence over any saved route. Keep creator familiarity, artwork reactions, recommendation labels and follow authority distinct.
- Preserve the distinction between known-empty, confirmed unavailable and transient recommendation evidence. A copied network address must be the configured HTTPS origin and must not confer identity. Do not confuse a two-context HTTPS check with physical LAN deployment.
- Keep recommendation progress polling separate from card reads. Freeze ordering for an active authorized reading plan and revalidate the selected artwork against current controls. Do not use a reading ticket to confer authority.
- Keep ranking evidence and collection cursors in shared core services. Expose only the resulting card projection. A read from a different owner, rating scope or inapplicable generation must not satisfy an evidence check.
- Keep creators' cached size observations separate from current artwork explanations and fresh ranking eligibility. Test settings storage failures without logging the failing private path or falsely reporting a save.
- Preserve the [Foundation Preview shell and visual baselines](docs/roadmap/foundation-preview.md). Drive the built bundle, cover dark and light on desktop and tablet, and compare changed screenshots before updating the local reference. Track pending parity in batches rather than marking the milestone ready after a UI check.
- Keep one whole-requirement disposition per parity row. Regenerate and verify the Foundation Preview counts with `uv run --locked python scripts/parity_progress.py --write` after changing a disposition. Test-case counts are never parity counts.
- Drive the real application with isolated data through every applicable user workflow. Check console and network behavior, capture and personally inspect desktop and tablet screenshots, correct defects and rerun the regressions. Use synthetic services only outside the production execution path.
- Use the [bounded verification gate](docs/operations/verification.md) for acceptance. A timeout is a diagnosed failure, never a skip, a passed gate or a reason to terminate an unrelated interactive process.
- Before any authorized first push, consult the [pre-GitHub audit](docs/audits/PRE_GITHUB_AUDIT.md). The staged identity must match explicit repository-local pseudonymous settings. Never add runtime databases, operator caches, key files or raw evidence. Verify whole-history privacy separately from the staged guard. Record only redacted live acceptance evidence.
- Keep an unreadable saved policy in loopback-only recovery. Do not initialize credentials, private stores or jobs until valid settings are restored and the owner restarts. Exercise backup write/restore faults against disposable archives.
- Keep a dependency and acceptance map. Distinguish implemented, browser-verified with fixtures, live-verified, partial, blocked and missing. A service outage blocks only dependent work. Never pass a blocked requirement or call dependent work complete.
- Do not ship auth bypasses, hardcoded success paths, hidden unfinished controls or test fixtures. Preserve existing security and privacy requirements.
- Keep temporary sign-in service failures, verified denials, and first-time enrollment distinct in browser acceptance. Shared account controls may recover a scoped read, never replay an uncertain mutation.
- Keep legacy migration sources read-only. Site and module requests may not select a filesystem path. Verify scoped, transactional import and repeat behavior on isolated copies before claiming data parity.
- Before closing a phase, review it independently from architecture, security, QA and end-user perspectives. Seek defects and test failure paths as well as normal usage. Record evidence and unresolved gates.
- Resolve ordinary implementation defects without asking. Escalate only external authority, unavailable prerequisites, destructive operations or changes to approved requirements. Update the ledger and reproducible audit evidence as work progresses.
