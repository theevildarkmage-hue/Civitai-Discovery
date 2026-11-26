# P0 — Reference and stack evidence

Gate: PASS for P0 planning and reference only. R11/R27 have P0 evidence. R16 platform and scale targets and R28 staging budget controls remain later verification. No 4.0 runtime exists at this checkpoint.

Legacy tag and main pinned at 6a4f87afa32cd92d824c54a5af802fdf2d01350b. See the parity register, issues register, ADR-0001, threat model, quota budget and test plan. The legacy process was actual development source with a challenge-bound disposable fixture profile and server egress disabled. The browser signed-out state came from the real server; signed-in UI used the legacy synthetic gallery/profile response fixture. No real account, production/Supabase network traffic or live login was tested.

## Commands and results

- `git ls-remote` for stable and main and `git archive --format=tar` from the sibling read-only checkout, exit 0 each. No legacy Git history imported.
- `uv venv artifacts/p0/reference/venv` and `uv pip install --python <reference-venv-python> -r <export>/requirements.txt playwright==1.61.0`, exit 0. Development reference used CPython 3.12.11 on Windows.
- `<reference-base-python> scripts/p0_reference.py artifacts/p0/reference/source artifacts/p0/reference/run-04`, exit 0. Prepend reference venv site-packages via PYTHONPATH and invoke the underlying base executable directly so the Windows process PID matches the harness receipt. Initial venv-launcher runs failed closed on the process ownership check. The ownership assertion was not weakened.
- `<reference-base-python> tests/<id>.py` in exported reference source, explicitly enabling that source on PYTHONPATH and stripping inherited service variables. 13 passed, none skipped. An initial lan_security invocation could not import server without the source import path, then passed with the path set. See legacy-regressions.json and legacy-regressions-retry.json under run-04. Cases: first_launch, navigation_startup_browser, content_toggle_persistence_browser, capture_recovery, half_day_blocks, merged_day, sqlite_concurrency, reaction_weighted_taste, foryou_volume_balance, timemachine_filters_browser, video_visibility_responsive_browser, oauth_refresh_race, lan_security.
- `uv run --no-project --python 3.14 --with pyinstaller==6.21.0 pyinstaller --noconfirm --onedir ... probe.py`, exit 0. Frozen probe exit 0, SQLite 3.50.4 with WAL, parameterized read/write and integrity check. Evidence under artifacts/p0/package. Local packaging feasibility only. Clean-machine Windows and Linux package gates belong to P9.

## Browser and visual inspection

Chromium desktop 1440×900, tablet 768×1024 and mobile 390×844. Artifacts under artifacts/p0/reference/run-04. Screenshot names are welcome, gallery, filters, time and profile with viewport width appended. Inspected all 15 in contact.png. Selected tab persisted after reload. The filters opened and dismissed using Escape. No document overflow or browser page/console/network failures in the recorded run.

Desktop fit four gallery cards and displayed filters alongside them. Tablet fit two cards and stacked navigation labels. Mobile showed a single column and contained the filters in a tall overlay. The source-environment notice took much of the first mobile screen and pushed the sign-in button below the fold. Do not carry this banner density into the new shell. Time Machine images at capture are loading/skeleton baselines, not proof of full historical browsing. Profile layout is sparse fixture coverage. Actual LAN devices, live OAuth, containers, and production Community were not in this gate.

Next phase: create the P1 governance/check runner and build the real health endpoint; verify test failures propagate in negative controls and inspect browser smoke from a clean checkout.
