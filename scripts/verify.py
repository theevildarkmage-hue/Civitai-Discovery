"""Run the same ordered verification gate locally and in CI."""

import argparse
import json
import os
import signal
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.verification_process import (  # noqa: E402
    INTERRUPTED,
    StageResult,
    run_stage,
    terminate_as_interrupt,
)
from scripts.verify_pytest import LIMIT_ENV, TEST_SECONDS, TRACE_ENV  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    focused = parser.add_mutually_exclusive_group()
    focused.add_argument("--pytest", nargs=argparse.REMAINDER, help="Bound a targeted pytest run.")
    focused.add_argument("--visual", action="store_true", help="Bound the strict image comparison.")
    options = parser.parse_args()
    if options.pytest == []:
        parser.error("Supply at least one pytest argument, or omit --pytest for the full gate.")
    npm = "npm.cmd" if os.name == "nt" else "npm"
    python = sys.executable
    # seconds per stage. Collection and session fixtures also fall under the
    # pytest process limit, even before an individual test watchdog is armed.
    steps = [
        ("privacy and architecture guard", 90, (python, "scripts/guard.py")),
        ("parity tracker", 30, (python, "scripts/parity_progress.py")),
        ("Python formatting", 60, (python, "-m", "ruff", "format", "--check", ".")),
        ("Python lint", 60, (python, "-m", "ruff", "check", ".")),
        ("Python types", 180, (python, "-m", "mypy")),
        ("browser formatting", 90, (npm, "run", "format:check")),
        ("browser types", 90, (npm, "run", "typecheck")),
        ("production browser bundle", 120, (npm, "run", "build")),
        ("pytest acceptance", 1500, (python, "-m", "pytest", "-q", "--durations=12")),
    ]
    targeted = options.pytest is not None
    if targeted:
        steps = [("focused pytest", 1500, (python, "-m", "pytest", "-q", *options.pytest))]
    elif options.visual:
        steps = [
            ("strict local visual comparison", 30, (python, "scripts/preview_visuals.py", "check"))
        ]
    location = ROOT / "artifacts" / "verification"
    location.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=location))
    statuses: list[StageResult] = []
    environment = {
        **os.environ,
        LIMIT_ENV: str(TEST_SECONDS),
        TRACE_ENV: str(run / "timeout-trace.log"),
        "UV_HTTP_TIMEOUT": "30",
        "UV_HTTP_RETRIES": "2",
        "npm_config_fetch_timeout": "30000",
        "npm_config_fetch_retries": "1",
    }
    with (run / "run.log").open("w", encoding="utf-8", buffering=1) as log:

        def emit(line: str) -> None:
            log.write(line + "\n")
            # Preserve Unicode in the UTF-8 receipt while supporting legacy Windows consoles.
            encoding = sys.stdout.encoding or "utf-8"
            print(line.encode(encoding, errors="replace").decode(encoding), flush=True)

        emit(f"[verify] Local evidence: {run.relative_to(ROOT).as_posix()}")
        if targeted:
            emit("[verify] Targeted tests only. This run cannot close an acceptance gate.")
        elif options.visual:
            emit(
                "[verify] Visual comparison only. Browser capture and full acceptance stay separate."
            )
        for name, budget, step in steps:
            result = run_stage(
                name,
                step,
                ROOT,
                environment,
                emit,
                timeout=budget,
                test_timeout=TEST_SECONDS
                if name in ("pytest acceptance", "focused pytest")
                else None,
            )
            statuses.append(result)
            (run / "summary.json").write_text(
                json.dumps([asdict(stage) for stage in statuses], indent=2) + "\n", encoding="utf-8"
            )
            if result.status:
                return result.status if result.status > 0 else 128 - result.status
        if targeted:
            emit("[verify] Targeted tests passed.")
        elif options.visual:
            emit("[verify] Strict visual comparison passed.")
        else:
            emit(f"[verify] All {len(statuses)} stages passed.")
        return 0


if __name__ == "__main__":
    if os.name == "posix":
        signal.signal(signal.SIGTERM, terminate_as_interrupt)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(INTERRUPTED)
