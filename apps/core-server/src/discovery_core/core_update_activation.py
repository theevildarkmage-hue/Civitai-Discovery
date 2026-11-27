"""Short, atomic core installation transitions for a separately owned launcher."""

import base64
import binascii
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, ValidationError

from .core_release import (
    MAX_RECEIPT,
    CoreAsset,
    CorePlatform,
    CoreRelease,
    CoreReleaseError,
    ReleaseModel,
    authenticate_release_document,
    select_upgrade,
    verify_release_document,
    version_key,
)
from .state import atomic_write, installation_lock

MAX_ENCODED = 4 * ((MAX_RECEIPT + 2) // 3)
MAX_STATE = 2 * MAX_ENCODED + 2048
Result = Literal["installed", "rolled-back"]


class ApprovedBuild(ReleaseModel):
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    receipt: Annotated[str, Field(min_length=1, max_length=MAX_ENCODED)]


class InstallState(ReleaseModel):
    active: ApprovedBuild
    pending: ApprovedBuild | None = None
    phase: Literal["idle", "scheduled", "trial"] = "idle"
    outcome: Result | None = None


def _stamp(digest: str, receipt: bytes) -> ApprovedBuild:
    return ApprovedBuild(digest=digest, receipt=base64.b64encode(receipt).decode("ascii"))


class CoreActivation:
    def __init__(
        self,
        install: Path,
        data: Path,
        key: Ed25519PublicKey,
        platform: CorePlatform,
        clock: Callable[[], float] = time.time,
    ) -> None:
        install_root = install.resolve()
        data_root = data.resolve()
        if install_root.is_relative_to(data_root) or data_root.is_relative_to(install_root):
            raise CoreReleaseError("install-overlaps-data")
        if install.is_symlink() or install.is_junction():
            raise CoreReleaseError("install-root")
        self.install = install_root
        self.state = install_root / "core-install.json"
        self.key = key
        self.platform = platform
        self.clock = clock

    def _read(self) -> InstallState:
        try:
            if self.state.is_symlink():
                raise CoreReleaseError("install-state")
            with self.state.open("rb") as handle:
                data = handle.read(MAX_STATE + 1)
            if len(data) > MAX_STATE:
                raise CoreReleaseError("install-state")
            state = InstallState.model_validate_json(data)
            if (state.phase == "idle") != (state.pending is None):
                raise CoreReleaseError("install-state")
            return state
        except OSError, ValidationError:
            raise CoreReleaseError("install-state") from None

    def _write(self, state: InstallState) -> None:
        atomic_write(self.state, state.model_dump_json())

    def identity(
        self, approved: ApprovedBuild, *, require_fresh: bool = False
    ) -> tuple[CoreRelease, CoreAsset]:
        try:
            raw = base64.b64decode(approved.receipt, validate=True)
        except binascii.Error:
            raise CoreReleaseError("install-receipt") from None
        receipt = (
            verify_release_document(raw, self.key, int(self.clock()))
            if require_fresh
            else authenticate_release_document(raw, self.key)
        )
        matches = [
            (release, asset)
            for release in receipt.releases
            for asset in release.assets
            if asset.platform == self.platform and asset.sha256 == approved.digest
        ]
        if len(matches) != 1:
            raise CoreReleaseError("install-receipt")
        return matches[0]

    def initialize(self, receipt: bytes, digest: str) -> None:
        with installation_lock(self.install / "control-lock"):
            if self.state.exists() or self.state.is_symlink():
                raise CoreReleaseError("install-already-initialized")
            approved = _stamp(digest, receipt)
            self.identity(approved, require_fresh=True)
            self._write(InstallState(active=approved))

    def schedule(self, receipt: bytes, digest: str) -> None:
        with installation_lock(self.install / "control-lock"):
            saved = self._read()
            if saved.phase != "idle":
                raise CoreReleaseError("install-busy")
            active, _ = self.identity(saved.active)
            current = verify_release_document(receipt, self.key, int(self.clock()))
            upgrade = select_upgrade(current, active.version, active.channel, self.platform)
            if upgrade is None or upgrade[1].sha256 != digest or digest == saved.active.digest:
                raise CoreReleaseError("install-not-upgrade")
            self._write(
                InstallState(
                    active=saved.active, pending=_stamp(digest, receipt), phase="scheduled"
                )
            )

    def begin_boot(self) -> tuple[ApprovedBuild, bool]:
        """The caller holds the separate launcher lock across the complete child lifetime."""
        with installation_lock(self.install / "control-lock"):
            saved = self._read()
            active, _ = self.identity(saved.active)
            if saved.pending is None:
                return saved.active, False
            if saved.phase == "scheduled":
                try:
                    pending, _ = self.identity(saved.pending, require_fresh=True)
                    if (active.channel == "stable" and pending.channel != "stable") or version_key(
                        pending.version
                    ) <= version_key(active.version):
                        raise CoreReleaseError("install-channel")
                except CoreReleaseError:
                    pass
                else:
                    # Commit the attempted trial before any executable is started.
                    self._write(saved.model_copy(update={"phase": "trial"}))
                    return saved.pending, True
            # A crash during trial or an expired pending release can never replace active files.
            self._write(InstallState(active=saved.active, outcome="rolled-back"))
            return saved.active, False

    def settle_trial(self, approved: ApprovedBuild, *, ready: bool) -> ApprovedBuild:
        with installation_lock(self.install / "control-lock"):
            saved = self._read()
            if saved.phase != "trial" or saved.pending != approved:
                raise CoreReleaseError("install-trial-mismatch")
            selected = approved if ready else saved.active
            self._write(
                InstallState(active=selected, outcome="installed" if ready else "rolled-back")
            )
            return selected

    def status(self) -> InstallState:
        return self._read()
