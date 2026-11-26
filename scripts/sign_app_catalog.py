"""Offline owner review step. Never sends data or writes to a hosted project."""

import argparse
import base64
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core.app_catalog import CAP, CatalogDocument


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument(
        "key_file", type=Path, help="Separately protected, raw Ed25519 private key."
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.document.open("rb") as source:
        raw = source.read(CAP + 1)
    if len(raw) > CAP:
        parser.error("Catalog input exceeded its byte limit.")
    data = CatalogDocument.model_validate_json(raw).model_dump_json().encode()
    with args.key_file.open("rb") as key_file:
        private = Ed25519PrivateKey.from_private_bytes(key_file.read(33))
    wrapped = json.dumps(
        {
            "payload": base64.b64encode(data).decode(),
            "signature": base64.b64encode(private.sign(data)).decode(),
        },
        separators=(",", ":"),
    )
    if len(wrapped.encode()) > 48 * 1024:
        parser.error("Signed envelope exceeded the hosted configuration budget.")
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        output.write(wrapped + "\n")


if __name__ == "__main__":
    main()
