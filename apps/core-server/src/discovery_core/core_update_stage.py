"""Stream and verify a core package in private staging without touching the active runtime."""

import hashlib
import re
import shutil
import stat
import struct
import tempfile
import time
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Annotated, BinaryIO, Literal

from pydantic import Field, ValidationError

from .core_release import (
    CoreAsset,
    CoreChannel,
    CorePlatform,
    CoreRelease,
    CoreReleaseError,
    ReleaseModel,
)
from .runtime_scratch import has_potential_projection, runtime_projection

IDENTITY_FILE = "release-identity.json"
OWNED_VERSION = ".discovery-staged-version"
VERSION_DIR = re.compile(r"[0-9a-f]{64}")
RETAINED_VERSIONS = 2
MAX_IDENTITY = 8 * 1024
MAX_ITEMS = 12_000
MAX_CENTRAL = 4 * 1024 * 1024
MAX_EXPANDED = 1280 * 1024 * 1024
MAX_ENTRY = 256 * 1024 * 1024
BLOCK = 64 * 1024
STAGE_SECONDS = 125
EOCD = struct.Struct("<4s4H2LH")
COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,120}")
RESERVED = frozenset(
    {
        "aux",
        "con",
        "nul",
        "prn",
        *(f"com{x}" for x in range(1, 10)),
        *(f"lpt{x}" for x in range(1, 10)),
    }
)


class InstallIdentity(ReleaseModel):
    schema_version: Annotated[Literal[1], Field(alias="schema")]
    product: Literal["civitai-discovery"]
    version: str
    channel: CoreChannel
    platform: CorePlatform
    tag: str
    source_commit: str
    source_dirty: Literal[False]


def _check_end_record(path: Path) -> int:
    # Bound the central directory before ZipFile allocates any directory metadata.
    with path.open("rb") as handle:
        handle.seek(-EOCD.size, 2)
        end = handle.tell()
        signature, disk, central_disk, at_disk, total, size, offset, comment = EOCD.unpack(
            handle.read(EOCD.size)
        )
    if (
        signature != b"PK\x05\x06"
        or disk
        or central_disk
        or at_disk != total
        or not 2 <= total <= MAX_ITEMS
        or not 0 < size <= MAX_CENTRAL
        or offset + size != end
        or comment
    ):
        raise CoreReleaseError("package-directory")
    return int(total)


def _qualified(info: zipfile.ZipInfo) -> PurePosixPath:
    name = info.orig_filename
    relative = name[:-1] if info.is_dir() else name
    parts = relative.split("/")
    kind = stat.S_IFMT(info.external_attr >> 16)
    if (
        not 1 <= len(parts) <= 16
        or any(
            COMPONENT.fullmatch(part) is None
            or part.endswith(".")
            or part.split(".", 1)[0].lower() in RESERVED
            for part in parts
        )
        or len(relative) > 200
        or (
            name != IDENTITY_FILE
            and (parts[0] != "runtime" or len(parts) == 1 and not info.is_dir())
        )
        or kind not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG)
        or (info.flag_bits & 1)
        or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        or info.file_size > MAX_ENTRY
        or (info.is_dir() and info.file_size != 0)
    ):
        raise CoreReleaseError("package-path")
    return PurePosixPath(*parts)


def _identity(raw: bytes, release: CoreRelease, platform: CorePlatform) -> None:
    identity = InstallIdentity.model_validate_json(raw)
    if (
        identity.product,
        identity.version,
        identity.channel,
        identity.platform,
        identity.tag,
        identity.source_commit,
    ) != (
        release.product,
        release.version,
        release.channel,
        platform,
        release.tag,
        release.source_commit,
    ):
        raise CoreReleaseError("package-identity")


def _extract(
    source: Path, out: Path, release: CoreRelease, platform: CorePlatform, deadline: float
) -> None:
    expected_items = _check_end_record(source)
    with zipfile.ZipFile(source) as zipped:
        items: dict[PurePosixPath, zipfile.ZipInfo] = {}
        folded: dict[str, str] = {}
        expanded = 0
        directory = zipped.infolist()
        if len(directory) != expected_items:
            raise CoreReleaseError("package-directory")
        for entry in directory:
            path = _qualified(entry)
            expanded += entry.file_size
            if path in items or expanded > MAX_EXPANDED:
                raise CoreReleaseError("package-entry")
            for part in (path, *path.parents):
                name = part.as_posix()
                if folded.setdefault(name.casefold(), name) != name:
                    raise CoreReleaseError("package-entry")
            items[path] = entry

        for path in items:
            for parent in path.parents:
                if (parent_info := items.get(parent)) is not None and not parent_info.is_dir():
                    raise CoreReleaseError("package-entry")
        identity = items.get(PurePosixPath(IDENTITY_FILE))
        entrypoint = PurePosixPath(
            "runtime", "discovery.exe" if platform == "windows-x64" else "discovery"
        )
        executable_info = items.get(entrypoint)
        if (
            identity is None
            or identity.is_dir()
            or identity.file_size > MAX_IDENTITY
            or executable_info is None
            or executable_info.is_dir()
            or not executable_info.file_size
        ):
            raise CoreReleaseError("package-identity")
        _identity(zipped.read(identity), release, platform)

        remaining = MAX_EXPANDED
        for path, item in items.items():
            local = out.joinpath(*path.parts)
            if item.is_dir():
                local.mkdir(mode=0o700, parents=True, exist_ok=True)
                continue
            local.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            count = 0
            with zipped.open(item) as stream, local.open("xb") as destination:
                while block := stream.read(BLOCK):
                    if time.monotonic() >= deadline:
                        raise CoreReleaseError("package-time")
                    count += len(block)
                    remaining -= len(block)
                    if remaining < 0 or count > item.file_size:
                        raise CoreReleaseError("package-entry")
                    destination.write(block)
                if count != item.file_size:
                    raise CoreReleaseError("package-entry")
            if platform == "linux-x64":
                executable = path == entrypoint or bool(item.external_attr >> 16 & stat.S_IXUSR)
                local.chmod(0o700 if executable else 0o600)


def _copy_verified(
    target: Path, asset: CoreAsset, blocks: Iterable[bytes], deadline: float
) -> None:
    digest = hashlib.sha256()
    count = 0
    with target.open("xb") as output:
        for block in blocks:
            if time.monotonic() >= deadline:
                raise CoreReleaseError("package-time")
            count += len(block)
            if count > asset.size:
                raise CoreReleaseError("package-size")
            digest.update(block)
            output.write(block)
    if count != asset.size:
        raise CoreReleaseError("package-size")
    if digest.hexdigest() != asset.sha256:
        raise CoreReleaseError("package-digest")


def stage_release(
    directory: Path, release: CoreRelease, asset: CoreAsset, blocks: Iterable[bytes]
) -> Path:
    if asset not in release.assets:
        raise CoreReleaseError("asset-identity")
    try:
        if directory.is_symlink() or directory.is_junction():
            raise CoreReleaseError("package-staging")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        ready = directory / asset.sha256
        if ready.exists() or ready.is_symlink() or ready.is_junction():
            raise CoreReleaseError("package-staging")
        with tempfile.TemporaryDirectory(prefix="core-stage-", dir=directory) as temporary:
            deadline = time.monotonic() + STAGE_SECONDS
            work = Path(temporary) / "verified"
            work.mkdir(mode=0o700)
            downloaded = work / "release.zip"
            _copy_verified(downloaded, asset, blocks, deadline)
            _extract(downloaded, work / "tree", release, asset.platform, deadline)
            (work / OWNED_VERSION).write_text(_version_receipt(asset.sha256), encoding="ascii")
            work.rename(ready)
        return ready
    except OSError, zipfile.BadZipFile, RuntimeError, ValidationError, zlib.error:
        raise CoreReleaseError("package-staging") from None


def _version_receipt(digest: str) -> str:
    return "discovery-staged-version-v1 " + digest + "\n"


def prune_staged_versions(install: Path, protected: frozenset[str]) -> None:
    """Prune only our own unpublished/retired versions with no live projection."""
    scratch, directory = install / "runtime-scratch", install / "versions"
    if any(path.is_symlink() or path.is_junction() for path in (scratch, directory)):
        return
    if not directory.is_dir() or has_potential_projection(scratch):
        return
    base = directory.resolve(strict=True)
    candidates: list[tuple[int, Path]] = []
    for child in islice(base.iterdir(), 256):
        if (
            not VERSION_DIR.fullmatch(child.name)
            or child.name in protected
            or child.is_symlink()
            or child.is_junction()
            or not child.is_dir()
            or child.resolve().parent != base
        ):
            continue
        try:
            if {item.name for item in islice(child.iterdir(), 4)} != {
                "release.zip",
                "tree",
                OWNED_VERSION,
            }:
                continue
            marker = child / OWNED_VERSION
            if any(
                item.is_symlink() or item.is_junction()
                for item in (marker, child / "release.zip", child / "tree")
            ):
                continue
            info = marker.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 100:
                continue
            with marker.open("r", encoding="ascii") as handle:
                if handle.read(101) != _version_receipt(child.name):
                    continue
            candidates.append((info.st_mtime_ns, child))
        except OSError, UnicodeError:
            continue
    for _, retired in sorted(candidates, reverse=True)[RETAINED_VERSIONS:]:
        try:
            shutil.rmtree(retired)
        except OSError:
            # Housekeeping must not prevent the verified active version from starting.
            continue


@contextmanager
def runtime_image(
    install: Path, release: CoreRelease, asset: CoreAsset
) -> Iterator[tuple[Path, BinaryIO]]:
    """Launch only from a fresh projection of the signed bytes, not an edited staged tree."""
    versions = install / "versions"
    approved = versions / asset.sha256
    stored = approved / "release.zip"
    scratch = install / "runtime-scratch"
    if asset not in release.assets or any(
        path.is_symlink() or path.is_junction() for path in (versions, approved, stored, scratch)
    ):
        raise CoreReleaseError("package-staging")
    try:
        if not stat.S_ISREG(stored.lstat().st_mode):
            raise CoreReleaseError("package-staging")
        with runtime_projection(scratch) as (work, lease):
            snapshot = work / "release.zip"
            tree = work / "tree"
            deadline = time.monotonic() + STAGE_SECONDS
            with stored.open("rb") as source:
                _copy_verified(snapshot, asset, iter(lambda: source.read(BLOCK), b""), deadline)
            _extract(snapshot, tree, release, asset.platform, deadline)
            snapshot.unlink()
            executable = "discovery.exe" if asset.platform == "windows-x64" else "discovery"
            yield tree / "runtime" / executable, lease
    except OSError, zipfile.BadZipFile, RuntimeError, ValidationError, zlib.error:
        raise CoreReleaseError("package-staging") from None
