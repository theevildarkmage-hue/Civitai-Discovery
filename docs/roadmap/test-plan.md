# Verification plan

Install from locked development toolchains. Run format, lint, type, privacy, architecture and tests from a clean checkout at every phase. Run negative controls on isolated examples. Production paths and accounts are never test dependencies. Real provider and actual LAN/container proofs have distinct statuses from deterministic contract tests.

For each UI change use the real application in a disposable directory. Use Playwright desktop 1440×900, tablet 768×1024 and mobile 390×844 with bounded readiness. Capture screenshots and manually inspect them. Exercise keyboard, focus, accessible names, viewport overflow, reload/persisted behavior and relevant error states. Fail unexplained console/network errors. Track Firefox/WebKit separately and do not claim a physical device based on emulation.

Service checks: P3 identity state/rotation/session denial and isolated store policy. P4 missing/partial windows, bounded retry/refresh, filter consistency and transaction/restart behavior. P5 capability denial, scoping and fault/resource containment. P6 invalid packages, provenance and rollback. P7 behavior parity by module. P8 reversible migration with source fingerprint and count validation. P9 supported package/client matrix, data persistence, security, privacy and performance.

Provisional performance checkpoints are 150 MB idle RSS, 1% idle CPU (normalize CPU seconds to one core over a defined idle window), 5s startup, 100 ms cached API p95, 10M metadata records and 2 GB host memory. Report hardware, sample sizes, SQL plans and failing targets separately. No measurements are asserted yet.
