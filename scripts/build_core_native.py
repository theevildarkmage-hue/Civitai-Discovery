"""Build locally reviewable native core artifacts, without signing or publishing."""

import argparse
import hashlib
import json
import shutil
import subprocess  # noqa: S404
import sys
import tempfile
import zipfile
from pathlib import Path

from discovery_core.core_release import PRECEDENCE, version_key
from discovery_core.core_update_command import native_platform

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/core-server/src/discovery_core/web"


def git(*args: str) -> str:
    executable = shutil.which("git")
    if not executable:
        raise RuntimeError("Git is required for local release provenance.")
    return subprocess.check_output((executable, *args), cwd=ROOT, timeout=8, text=True).strip()  # noqa: S603


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if git("status", "--porcelain", "--untracked-files=no"):
        parser.error("Build from a clean tracked checkout.")
    if not (WEB / "index.html").is_file():
        parser.error("Build the production browser bundle first.")
    commit = git("rev-parse", "HEAD")
    stable = version_key(args.version)[3] == PRECEDENCE[None]
    platform = native_platform()
    filename = f"civitai-discovery-{args.version}-{platform}.zip"
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / filename
    if destination.exists() or destination.is_symlink():
        parser.error("Choose a new artifact destination.")

    with tempfile.TemporaryDirectory(prefix="native-build-", dir=args.output) as staging:
        work = Path(staging).resolve()
        suffix = ".exe" if platform == "windows-x64" else ""
        runtime = work / "runtime"
        tray = ("--hidden-import", "pystray", "--hidden-import", "PIL.ImageDraw") if suffix else ()
        subprocess.run(  # noqa: S603
            (
                sys.executable,
                "-m",
                "PyInstaller",
                "--noupx",
                "--onedir",
                "--name",
                "discovery",
                "--distpath",
                str(runtime),
                "--workpath",
                str(work / "obj"),
                "--specpath",
                str(work),
                "--collect-data",
                "tzdata",
                "--add-data",
                f"{WEB}:discovery_core/web",
                *tray,
                str(ROOT / "scripts/core_native_entry.py"),
            ),
            cwd=ROOT,
            check=True,
            timeout=180,
        )
        runtime = runtime / "discovery"
        assert (runtime / ("discovery" + suffix)).is_file()
        parcel = work / filename
        identity = {
            "schema": 1,
            "product": "civitai-discovery",
            "tag": f"v{args.version}",
            "version": args.version,
            "channel": "stable" if stable else "preview",
            "source_commit": commit,
            "source_dirty": False,
            "platform": platform,
        }
        with zipfile.ZipFile(
            parcel, mode="x", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as package:
            package.writestr("release-identity.json", json.dumps(identity, sort_keys=True))
            for file in sorted(runtime.rglob("*")):
                if file.is_symlink() or file.is_junction():
                    raise ValueError("A native bundle contains an unsupported link.")
                if file.is_file():
                    package.write(file, "runtime/" + file.relative_to(runtime).as_posix())
        with parcel.open("rb") as packaged:
            digest = hashlib.file_digest(packaged, "sha256").hexdigest()
        size = parcel.stat().st_size
        parcel.rename(destination)
        print(json.dumps({"name": filename, "size": size, "sha256": digest, **identity}))


if __name__ == "__main__":
    main()
