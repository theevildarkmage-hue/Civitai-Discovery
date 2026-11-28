"""Protect extracted launch projections across abrupt parent termination."""

import re
import shutil
import stat
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from typing import BinaryIO

BOOT_NAME = re.compile(r"boot-[a-f0-9]{32}")
MARKER = b"discovery-runtime-lease-v1\n"


def _posix_lock(lease: BinaryIO) -> None:
    if sys.platform != "win32":
        import fcntl

        fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _reclaim(scratch: Path, work: Path) -> None:
    if not BOOT_NAME.fullmatch(work.name) or work.is_symlink() or work.is_junction():
        return
    receipt = work / ".projection"
    lease_path = scratch / (work.name + ".lease")
    try:
        if not work.is_dir() or work.resolve(strict=True).parent != scratch or not _marked(receipt):
            return
        if lease_path.is_symlink() or lease_path.is_junction():
            return
        if not lease_path.exists():
            # A previous reaper may have stopped after verifying the released lease.
            shutil.rmtree(work)
            return
        if not stat.S_ISREG(lease_path.lstat().st_mode):
            return
        if sys.platform != "win32":
            with lease_path.open("rb") as proof:
                _posix_lock(proof)
                shutil.rmtree(work)
                lease_path.unlink()
            return
        # A non-delete-sharing handle, including one inherited by the child,
        # makes this unlink fail. Do not touch the tree while a child has it.
        lease_path.unlink()
        shutil.rmtree(work)
    except OSError:
        # Active lease, concurrent reaper or inaccessible files.
        return


def _marked(receipt: Path) -> bool:
    if receipt.is_symlink() or receipt.is_junction() or not stat.S_ISREG(receipt.lstat().st_mode):
        return False
    with receipt.open("rb") as proof:
        return proof.read(len(MARKER) + 1) == MARKER


def sweep_runtime_images(scratch: Path) -> None:
    if not scratch.is_dir() or scratch.is_symlink() or scratch.is_junction():
        return
    directory = scratch.resolve(strict=True)
    for work in islice(directory.iterdir(), 256):
        _reclaim(directory, work)


def has_potential_projection(scratch: Path) -> bool:
    if not scratch.exists():
        return False
    try:
        for index, entry in enumerate(islice(scratch.iterdir(), 257)):
            if index == 256:
                return True
            if entry.name.endswith(".lease") and BOOT_NAME.fullmatch(entry.name[:-6]):
                # The lease can exist before creation of the corresponding directory.
                return True
            receipt = entry / ".projection"
            if (
                BOOT_NAME.fullmatch(entry.name)
                and not entry.is_symlink()
                and not entry.is_junction()
                and receipt.exists()
                and _marked(receipt)
            ):
                return True
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


@contextmanager
def runtime_projection(scratch: Path) -> Iterator[tuple[Path, BinaryIO]]:
    """Create a lease before its work directory becomes visible to a reaper."""
    if scratch.is_symlink() or scratch.is_junction():
        raise OSError("Invalid runtime scratch location.")
    scratch.mkdir(mode=0o700, exist_ok=True)
    directory = scratch.resolve(strict=True)
    work = directory / ("boot-" + uuid.uuid4().hex)
    lease_path = directory / (work.name + ".lease")
    try:
        with lease_path.open("xb") as lease:
            _posix_lock(lease)
            work.mkdir(mode=0o700)
            with (work / ".projection").open("xb") as receipt:
                receipt.write(MARKER)
            yield work, lease
    finally:
        _reclaim(directory, work)
