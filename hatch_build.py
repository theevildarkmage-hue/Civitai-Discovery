"""Select only reviewed Python sources and the generated Vite bundle for distribution."""

import json
import re
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

CORE = "apps/core-server/src/discovery_core"
WEB = f"{CORE}/web"
MANIFEST = "package-source.txt"
VITE = f"{WEB}/release-manifest.json"
V3_LICENSE = "docs/third-party/civitai-artist-discovery-MIT.txt"
ROOT_FILES = (
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "hatch_build.py",
    MANIFEST,
)
ASSET = re.compile(r"assets/[A-Za-z0-9_-]+\.(?:js|css|png|svg|webp|woff2)")
PYTHON_SOURCE = re.compile(rf"{CORE}/(?:[a-z0-9_]+/)*[a-z0-9_]+\.py")


def plain_file(root: Path, relative: str) -> Path:
    path = root / relative
    for segment in (path, *path.parents):
        if segment == root:
            break
        if segment.is_symlink() or segment.is_junction():
            raise ValueError("Packaging paths must not use links.")
    if not path.is_file():
        raise ValueError("A required packaging input is missing.")
    return path


def bundle(root: Path) -> list[str]:
    with plain_file(root, VITE).open("rb") as handle:
        raw = handle.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError("The generated web manifest exceeds the distribution budget.")
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("index.html"), dict):
        raise ValueError("Build the web bundle before distribution.")
    result = {f"{WEB}/index.html"}
    for entry in manifest.values():
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            raise ValueError("The web manifest contains an invalid entry.")
        names = [entry["file"]]
        for key in ("assets", "css"):
            related = entry.get(key, [])
            if not isinstance(related, list):
                raise ValueError("The web manifest contains invalid dependencies.")
            names.extend(related)
        for name in names:
            if not isinstance(name, str) or not ASSET.fullmatch(name):
                raise ValueError("The web manifest contains an unsupported asset.")
            result.add(f"{WEB}/{name}")
    return sorted(result)


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        root = Path(self.root)
        paths = plain_file(root, MANIFEST).read_text(encoding="utf-8").splitlines()
        if (
            paths != sorted(set(paths))
            or V3_LICENSE not in paths
            or any(path != V3_LICENSE and not PYTHON_SOURCE.fullmatch(path) for path in paths)
        ):
            raise ValueError("The release source manifest is invalid.")
        files = paths + bundle(root)
        if self.target_name == "sdist":
            files += [*ROOT_FILES, VITE]
        mappings = {}
        for name in files:
            target = (
                "discovery_core/licenses/civitai-artist-discovery-MIT.txt"
                if self.target_name == "wheel" and name == V3_LICENSE
                else name
            )
            mappings[str(plain_file(root, name))] = target
        build_data["force_include"] = mappings
