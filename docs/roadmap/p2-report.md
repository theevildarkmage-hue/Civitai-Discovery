# P2 — Core shell, settings, network and recovery

Gate: PASS for P2. R02 remote provider login and Docker persistence, R06 optional module activation, R17 distribution audit, R22 module integration, R23 runtime module conditions and R24 package recovery continue in assigned later phases.

The delivered default shell has Workspace, App Manager, Settings and Diagnostics. A second vertical layout consumes the same page registry. A normal launch only shows the first-run gate. In authorized fixture sessions zero installed modules is usable. Core preferences use revisioned, atomic persistence; module schemas validate separate namespaces. Settings and Safe Mode persisted through actual test server restart. Three interrupted starts trigger persistent Safe Mode in receipt-level simulation. Logs are bounded and allowlist-based with a browser-initiated local export.

Adapted references: legacy first_launch and navigation_startup_browser informed the single gate and restored tab. content_toggle_persistence_browser motivated authoritative revisions and no stale visual theme override. lan_security informed Host/Origin checking, but its unauthenticated trusted-peer behavior is not carried forward. recovery, atomic_file and secure_backup informed data-preserving startup. No automatic backups.

## Verification

Windows x64 with P1 locked tools. Ran `uv run --locked python scripts/verify.py`, exit 0, 23 tests passed, none skipped. The suite includes all P1 regressions. Clean Vite build, Ruff format/lint, mypy, TypeScript and architecture/privacy checks passed. `uv build --no-sources` succeeded. Scoped `uv run --locked pip-audit --local --skip-editable` and npm audit found no known dependency vulnerabilities.

Real HTTPS test served the built app on a process-owned loopback socket, generated a disposable certificate and used a separate Chromium process. An authorized synthetic session read and wrote settings, while an independent unauthorized client was rejected. Reverse-proxy mode is an explicit loopback configuration with fixed Host/Origin policy, not evidence of physical LAN, container access or live provider sign-in. Those are later gates.

Browser evidence under artifacts/p2/shell. Visually inspected 13 Chromium screenshots at desktop 1440×900, tablet 768×1024 and mobile 390×844. Verified keyboard entry to the empty App Manager, focus, theme change, saved rating controls, invalid port with authoritative rejection, settings reload and diagnostics download. No unexpected errors in ready workflow or outbound requests. Session error and loading were synthetic response scenarios. Actual screenshots showed that the error below the desktop settings form could be missed, so the final design places the message at the port field, assigns accessible invalid state and returns focus there. Reran the full suite and inspected final captures.

Next: P3 build and test provider and Edge contracts, local vault and browser session security. Live checks need a registered test OAuth client and isolated Supabase service, not production credentials or an API key.
