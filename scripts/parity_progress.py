"""Render the Foundation Preview milestone counters from explicit register dispositions."""

import argparse
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "docs/V3_FEATURE_PARITY.md"
GATE = ROOT / "docs/roadmap/foundation-preview.md"
STATUSES = (
    "Passed",
    "Fixture-only",
    "Intentional difference",
    "Partial",
    "Failed",
    "Blocked",
    "Not implemented",
)
OPEN = "<!-- parity-progress:start -->"
CLOSE = "<!-- parity-progress:end -->"


def summary(register: str) -> str:
    ids = set()
    counts: Counter[str] = Counter()
    for row in re.finditer(r"^\| ([A-Z]\d{2}) \|.*$", register, re.MULTILINE):
        ident = row[1]
        dispositions = re.findall(r"<!-- disposition: ([a-z -]+) -->", row[0])
        if ident in ids or len(dispositions) != 1 or dispositions[0].capitalize() not in STATUSES:
            raise ValueError(f"Invalid or duplicate parity disposition for {ident}")
        status = dispositions[0].capitalize()
        if status == "Passed" and re.search(r"<!--\s*acceptance-open\b", row[0], re.I):
            raise ValueError(f"Passed disposition still has open acceptance for {ident}")
        ids.add(ident)
        counts[status] += 1
    if not ids:
        raise ValueError("The register is empty.")
    lines = [OPEN, "| Parity disposition | Requirements |", "| --- | ---: |"]
    lines.extend(f"| {status} | {counts[status]} |" for status in STATUSES)
    lines.extend((f"| **Total** | **{len(ids)}** |", CLOSE))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="Update the gate after auditing register changes."
    )
    args = parser.parse_args()
    original = GATE.read_text(encoding="utf-8")
    if (
        original.count(OPEN) != 1
        or original.count(CLOSE) != 1
        or original.index(OPEN) >= original.index(CLOSE)
    ):
        raise ValueError("Foundation Preview gate is missing its progress markers.")
    updated = (
        original[: original.index(OPEN)]
        + summary(REGISTER.read_text(encoding="utf-8"))
        + original[original.index(CLOSE) + len(CLOSE) :]
    )
    if args.write:
        GATE.write_text(updated, encoding="utf-8")
    elif original != updated:
        print(
            "Parity counts changed. Audit the register and run scripts/parity_progress.py --write."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
