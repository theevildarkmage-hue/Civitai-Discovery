"""Run the same ordered verification gate locally and in CI."""

import os
import subprocess  # noqa: S404
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    npm = "npm.cmd" if os.name == "nt" else "npm"
    python = sys.executable
    steps = [
        (python, "scripts/guard.py"),
        (python, "scripts/parity_progress.py"),
        (python, "-m", "ruff", "format", "--check", "."),
        (python, "-m", "ruff", "check", "."),
        (python, "-m", "mypy"),
        (npm, "run", "format:check"),
        (npm, "run", "typecheck"),
        (npm, "run", "build"),
        (python, "-m", "pytest", "-q"),
    ]
    for step in steps:
        print("verify:", " ".join(step[1:]), flush=True)
        result = subprocess.run(step, cwd=ROOT, check=False)  # noqa: S603
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
