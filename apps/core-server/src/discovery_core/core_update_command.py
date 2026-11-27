"""Local packaged installer entry point. It has no browser-supplied arguments."""

import argparse
import base64
import platform
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from pydantic import ValidationError

from .core_release import CorePlatform, CoreReleaseError, verify_release_document
from .core_update_activation import CoreActivation
from .core_update_config import CONFIG_VARIABLE, ManagedUpdatesConfig
from .core_update_launcher import CoreLauncher
from .core_update_stage import stage_release
from .state import installation_lock


def native_platform() -> CorePlatform:
    if platform.machine().lower() not in {"amd64", "x86_64"}:
        raise CoreReleaseError("unsupported-platform")
    if sys.platform == "win32":
        return "windows-x64"
    if sys.platform == "linux":
        return "linux-x64"
    raise CoreReleaseError("unsupported-platform")


def _interrupt(_signal: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument(
        "--release-key", type=Path, required=True, help="Pinned 32-byte public key."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--release-dir", type=Path, help="Read signed releases from a local directory."
    )
    src.add_argument("--release-base", help="Read signed core releases at a fixed HTTPS base.")
    parser.add_argument(
        "--install-version", help="Explicit initial release version for an uninitialized install."
    )
    parser.add_argument("app_arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    additional = args.app_arguments
    if additional[:1] == ["--"]:
        additional = additional[1:]
    if any(item == "--data-dir" or item.startswith("--data-dir=") for item in additional):
        parser.error("Pass the data directory only to the launcher.")
    try:
        with args.release_key.open("rb") as handle:
            raw_key = handle.read(33)
        config = ManagedUpdatesConfig(
            install=str(args.install_dir.resolve()),
            source=str(args.release_dir.resolve()) if args.release_dir else args.release_base,
            kind="local" if args.release_dir else "https",
            key=base64.b64encode(raw_key).decode("ascii"),
        )
        key, source, target = config.trusted_key(), config.locator(), native_platform()
        activation = CoreActivation(args.install_dir, args.data_dir, key, target)
        if args.install_version is not None:
            with installation_lock(activation.install / "launcher-lock"):
                if activation.state.exists() or activation.state.is_symlink():
                    raise CoreReleaseError("install-already-initialized")
                receipt = source.manifest()
                doc = verify_release_document(receipt, key, int(time.time()))
                match = next(
                    (
                        (release, asset)
                        for release in doc.releases
                        if release.version == args.install_version
                        for asset in release.assets
                        if asset.platform == target
                    ),
                    None,
                )
                if match is None:
                    raise CoreReleaseError("install-not-found")
                release, asset = match
                with source.asset(asset) as stream:
                    stage_release(activation.install / "versions", release, asset, stream)
                activation.initialize(receipt, asset.sha256)
        launcher = CoreLauncher(
            activation,
            ("--data-dir", str(args.data_dir.resolve()), *additional),
            {CONFIG_VARIABLE: config.model_dump_json()},
        )
        previous = signal.signal(signal.SIGTERM, _interrupt)
        try:
            raise SystemExit(launcher.run())
        finally:
            signal.signal(signal.SIGTERM, previous)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except OSError, CoreReleaseError, ValidationError, RuntimeError:
        parser.exit(
            1, "Civitai Discovery could not prepare or start the verified local installation.\n"
        )


if __name__ == "__main__":
    main()
