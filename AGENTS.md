# Civitai Discovery

Read the implementation playbook, phase ledger, traceability, current ADRs and applicable scoped instructions before changing code. Follow phase order and use the playbook's verification loop. Preserve unrelated work. Legacy source is read-only and production services are out of bounds.

Use synthetic accounts and media, disposable data and explicitly allowed fixture endpoints. Keep generated artifacts, private paths, credentials and identifiable evidence out of Git. Record actual test results and visually inspect browser evidence before passing a phase. Use only repository-scoped pseudonymous Git identity. Local commits only unless explicitly authorized.

Update the ledger and traceability with implementation locations, regression IDs, results, evidence and exact resume actions. Do not copy the old server or expose core internals to module code.

Hosted Supabase acceptance is deferred. Use only local fixtures for Community until the owner explicitly resumes hosted testing. The [phase ledger](docs/roadmap/phase-ledger.md) records the current gate and links to the next work.
