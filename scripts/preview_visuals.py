"""Compare owned-browser visual captures with a separately accepted local reference."""

import argparse
import hashlib
import shutil
from pathlib import Path

SHOTS = tuple(
    f"{surface}-{theme}-{width}.png"
    for surface in ("gallery", "account")
    for theme in ("dark", "light")
    for width in (1440, 768)
)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("record", "check"))
    parser.add_argument("--current", type=Path, default=Path("artifacts/foundation/visual"))
    parser.add_argument(
        "--reference", type=Path, default=Path("artifacts/foundation/visual-reference")
    )
    options = parser.parse_args()
    if options.current.resolve() == options.reference.resolve():
        parser.error("Use separate capture and reference directories.")
    missing = [name for name in SHOTS if not (options.current / name).is_file()]
    if missing:
        print("Missing captures: " + ", ".join(missing))
        return 1
    if options.operation == "record":
        options.reference.mkdir(parents=True, exist_ok=True)
        for name in SHOTS:
            shutil.copyfile(options.current / name, options.reference / name)
        print(f"Recorded {len(SHOTS)} reviewed baseline captures.")
        return 0
    differences = [
        name
        for name in SHOTS
        if not (options.reference / name).is_file()
        or digest(options.reference / name) != digest(options.current / name)
    ]
    if differences:
        print("Review these visual changes before recording a new reference:")
        for name in differences:
            print(name)
        return 1
    print(f"All {len(SHOTS)} captures match the local visual reference.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
