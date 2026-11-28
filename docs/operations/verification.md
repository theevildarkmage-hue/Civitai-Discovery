# Running the Foundation verification gate

Source distribution checks build a wheel and sdist from an isolated directory
with synthetic unapproved files. The distribution hook uses
`package-source.txt` for the reviewed core source files and the build-generated
Vite release manifest for browser assets. It never traverses package directories
to discover output. Update the tracked inventory when adding or removing a core
source file. Run `npm ci --ignore-scripts` and `npm run build` before
`uv build --no-sources`. Editable development installs may precede the browser
build. No test publishes the archives.

Run `uv run --locked python scripts/verify.py` from the repository root. This runs the privacy and architecture guard, parity validation, formatting, type checks, the production browser build and the complete pytest suite. It does not use a production account or hosted Supabase. After a local run, compare the capture set with `uv run --locked python scripts/verify.py --visual` when the approved, untracked reference images are available. This runs the same byte-for-byte comparison in a separately bounded 30-second stage with its own receipt and never replaces the baseline.

Every command runs with a wall-clock deadline. The acceptance suite gets 25 minutes in total, including collection and teardown, and each test gets three minutes including its setup and teardown. The gate names the current case and prints a heartbeat every 15 seconds. On Windows a Job Object owns the stage and its descendants. On Linux a dedicated subreaper also owns detached descendants such as browser processes that leave the stage's group. It reaps children under a separate cleanup deadline. Other POSIX hosts use the stage's process group. Normal exit, failure, timeout and interruption close only the owned tree. Interactive development servers and browsers started outside it are left alone. [Microsoft's Job Object documentation](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects). [Linux process subreaping](https://man7.org/linux/man-pages/man2/PR_SET_CHILD_SUBREAPER.2const.html).

Windows verifier stage launch and the owned CLI fault-test children use no-window flags. Keep output redirected to the existing receipt and do not switch to a visible console to diagnose a stalled test. Intentionally interactive native application workflows remain separate.

Each run keeps ignored local receipts under `artifacts/verification/run-*/`. `run.log` contains live output and reports a failed test as it happens, with its assertion location when available. `summary.json` records duration, exit status, last test, the first 64 distinct failure markers and reason for each completed stage. The complete traceback still appears in pytest's report. A watchdog adds the timed-out test and thread stacks to `timeout-trace.log`. A test or stage timeout exits 124, an interruption exits 130, and a supervisor setup or cleanup failure exits 125. A timeout is a failure. It does not skip the case, retry on its own, or make an incomplete gate pass.

Use `uv run --locked python scripts/verify.py --pytest <test-path>` for targeted diagnosis with the same per-case watchdog, owned subprocess cleanup and receipts. This is not an acceptance run. On POSIX a normal termination signal reaches the same cleanup path as an interruption. An unconditional kill such as SIGKILL cannot execute cleanup handlers in the killed process. If a bounded run fails, inspect the last start and end markers and timeout trace, fix the fixture or runtime defect, and rerun the affected case before retrying the complete gate. Do not raise the budget to conceal a regression.

The owned-listener fault test publishes its ready marker atomically after writing the port. This ensures its explicit interrupt cannot kill the listener between creating an empty marker and writing the port. The deadlines, exit-status checks and connection-closure assertion remain unchanged.

CI network operations have explicit connection or request budgets and enclosing step deadlines. The local loopback harness uses bounded startup, keep-alive and shutdown. Browser interactions and provider fixture calls also retain their request deadlines. The per-case watchdog is the upper bound if a library call or resource teardown stops responding.

The CI matrix runs the Ubuntu and Windows jobs independently so a failure on one system does not hide the other result. The updater-launcher integration cases assert the Windows creation flags and Job Object lifecycle, the POSIX process group behavior, and a real readiness and shutdown round trip on each runner. Browser tests wait for the actual view or request to finish before a reload or a simulated time jump. Keep the production Content Security Policy in effect for those tests.

The exact Gallery capture uses software drawing and compositing, waits for decoded covers and retains the actual app and stylesheet. Desktop runs have still shown an intermittent 141-pixel change confined to translucent carousel edges. The prior checkpoint produced the same variant in a control run. If this occurs, inspect the pixel delta, then recapture the affected viewport in isolation and rerun the same exact comparator. Keep all failed receipts. Never replace or normalize expected images just to match a raster variant. Browser acceptance still exercises regular Chromium rendering in other workflows.
