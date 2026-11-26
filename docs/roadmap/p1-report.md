# P1 — Governance and health shell

Gate: PASS for the foundation. Tested implementation checkpoint 6bcde9d. This phase does not establish complete R12 CI hosting or R21 independent package delivery. Those remain continuing requirements. No hosting, provider login or production access was performed.

The shell serves only built static assets and /healthz on loopback. Private features, API schema discovery and fixture identity are absent. The startup test fixture binds an owned ephemeral socket. Adapted legacy handling for synthetic ownership and pseudonymous commit hygiene without importing the old dispatcher. Guards detect forbidden source dependencies, credential-shaped material, private paths and emails, optional local denylist contents and effective Git identity. They are governance checks, not a runtime module sandbox. CI workflow declares the Windows/Linux matrix, but no hosted CI was triggered.

## Clean worktree evidence

Windows x64, CPython 3.14.6 as supplied by the pinned uv toolchain, Node 24.22.3. Node archive checked against upstream SHA-256. npm build tools are development-only. Browser version is Playwright Chromium pinned by Playwright 1.61.0. Used an explicit disposable uv environment outside the worktree to avoid an incomplete environment from the first interrupted setup.

| Command | Result |
|---|---|
| uv sync --locked | 0 |
| npm ci --ignore-scripts | 0 |
| uv run --locked python scripts/verify.py | 0, privacy and import guard, formatting, lint, Python and TS types, clean Vite build, 9 tests passed, none skipped |
| uv build --no-sources | 0, sdist and wheel |
| npm audit --audit-level=high | 0 findings |
| uv run --locked pip-audit --local --skip-editable | 0 findings; editable local application excluded |
| wheel ZIP inspection | 0, contains built HTML and hashed web assets; no tests packaged |

Negative controls on the exact CI verifier in the detached worktree were rejected with exit 1 for a forbidden import, unmistakably synthetic token and intentionally failing pytest regression. Removed each fixture after verifying the failure reason. The local pre-commit hook also ran against the staged implementation. No tests weakened. Evidence: artifacts/p1/clean-verification.log and negative-controls.log.

## Browser and visual evidence

Three ready screenshots and a simulated mobile health-error screenshot in artifacts/p1/smoke. The clean-worktree run reproduced them byte-for-byte. Inspected all four using inspection.png. The desktop and tablet health card stayed within the typography column. At 390px, body copy and the long error wrapped without clipping or sideways scroll. Checked successful health responses and repeat navigation at all three sizes, accessible status text and absence of unexpected browser console/network errors. The 503 in the error test is a browser fixture, not a server failure.

Next: P2 replaceable tab shell, validated settings, explicit network policy, local diagnostics and Safe Mode; retain the existing health checks and do not expose private settings before identity.
