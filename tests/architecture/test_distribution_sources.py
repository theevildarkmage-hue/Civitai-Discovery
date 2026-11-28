import json
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

from scripts.guard import ROOT, git
from scripts.verification_process import run_stage

CORE = "apps/core-server/src/discovery_core/"
WEB = f"{CORE}web/"
V3_LICENSE = "docs/third-party/civitai-artist-discovery-MIT.txt"
ROOT_FILES = {
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "hatch_build.py",
    "package-source.txt",
}


def test_distribution_manifest_is_exactly_the_tracked_runtime_source() -> None:
    tracked = set(git("ls-files", "-z", "--", CORE).decode().rstrip("\x00").split("\x00"))
    configured = (ROOT / "package-source.txt").read_text(encoding="utf-8").splitlines()
    assert configured == sorted(tracked | {V3_LICENSE})


def test_distributions_exclude_unapproved_files_from_a_dirty_source_tree(tmp_path: Path) -> None:
    source = tmp_path / "source"
    out = tmp_path / "dist"
    configured = set((ROOT / "package-source.txt").read_text(encoding="utf-8").splitlines())
    index = json.loads((ROOT / WEB / "release-manifest.json").read_text(encoding="utf-8"))
    bundle = {f"{WEB}index.html"} | {
        WEB + name
        for entry in index.values()
        for name in (entry["file"], *entry.get("css", []), *entry.get("assets", []))
    }
    expected = configured | bundle | ROOT_FILES | {f"{WEB}release-manifest.json"}
    for name in expected:
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    for name in (
        f"{CORE}runtime-fixture.py",
        f"{CORE}settings.json",
        f"{CORE}social-signals.json",
        f"{WEB}identity.vault",
        f"{WEB}assets/index-UNLISTED.js",
    ):
        (source / name).write_text("synthetic package canary", encoding="utf-8")

    uv = shutil.which("uv")
    assert uv is not None
    outcome = run_stage(
        "Isolated source distribution",
        (uv, "build", "--no-sources", "--offline", "--out-dir", str(out)),
        source,
        os.environ,
        lambda _: None,
        timeout=60,
    )
    assert outcome.status == 0, f"Isolated wheel and sdist build failed with {outcome.status}"
    with tarfile.open(next(out.glob("*.tar.gz"))) as archive:
        names = {item.name.split("/", 1)[1] for item in archive.getmembers() if item.isfile()}
    assert names == expected | {"PKG-INFO"}
    with zipfile.ZipFile(next(out.glob("*.whl"))) as archive:
        members = archive.namelist()
    prefix = "apps/core-server/src/"
    payload = {name for name in members if ".dist-info/" not in name}
    assert payload == {
        name.removeprefix(prefix) for name in configured | bundle if name.startswith(prefix)
    } | {"discovery_core/licenses/civitai-artist-discovery-MIT.txt"}
    assert {
        name.split("/licenses/", 1)[1] for name in members if ".dist-info/licenses/" in name
    } == {
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
    }
