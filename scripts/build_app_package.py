"""Create a deterministic prebuilt .cadapp and print its SHA-256."""

import argparse
import hashlib
import io
import zipfile
from pathlib import Path

from discovery_core.module_contracts import ModulePackage
from discovery_core.package_format import MAX_MANIFEST, verify_package


def build(source: Path) -> bytes:
    if source.is_symlink() or not source.is_file():
        raise ValueError("Select a regular app.json file.")
    with source.open("rb") as stream:
        data = stream.read(MAX_MANIFEST + 1)
    if len(data) > MAX_MANIFEST:
        raise ValueError("Manifest exceeds the package size limit.")
    canonical = ModulePackage.model_validate_json(data).model_dump_json().encode("utf-8")
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        entry = zipfile.ZipInfo("app.json")
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, canonical, compress_type=zipfile.ZIP_DEFLATED)
    result = payload.getvalue()
    verify_package(result, hashlib.sha256(result).hexdigest())
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.suffix != ".cadapp":
        parser.error("Output must end in .cadapp.")
    package = build(args.source)
    with args.output.open("xb") as output:
        output.write(package)
    print(hashlib.sha256(package).hexdigest())


if __name__ == "__main__":
    main()
