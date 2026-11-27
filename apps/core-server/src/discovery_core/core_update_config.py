"""The trusted launcher supplies the only source and key for managed updates."""

import base64
import binascii
import os
from pathlib import Path
from typing import Annotated, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, ValidationError

from .core_release import CoreReleaseError, ReleaseModel
from .core_update_activation import CoreActivation
from .core_update_checks import CoreUpdateChecks
from .core_update_source import HttpsReleaseSource, LocalReleaseSource
from .core_update_stage import InstallIdentity
from .core_updates import CoreUpdates, UpdateSource
from .state import SettingsStore

CONFIG_VARIABLE = "DISCOVERY_MANAGED_UPDATE"


class ManagedUpdatesConfig(ReleaseModel):
    install: Annotated[str, Field(min_length=1, max_length=2000)]
    source: Annotated[str, Field(min_length=1, max_length=2000)]
    kind: Literal["local", "https"]
    key: Annotated[str, Field(min_length=44, max_length=44)]

    def trusted_key(self) -> Ed25519PublicKey:
        try:
            return Ed25519PublicKey.from_public_bytes(base64.b64decode(self.key, validate=True))
        except ValueError, binascii.Error:
            raise CoreReleaseError("install-key") from None

    def locator(self) -> UpdateSource:
        if self.kind == "local":
            path = Path(self.source)
            if not path.is_absolute():
                raise CoreReleaseError("release-source")
            return LocalReleaseSource(path)
        return HttpsReleaseSource(self.source)


def configured_updates(
    data: Path, settings: SettingsStore, build: InstallIdentity | None
) -> CoreUpdates | None:
    raw = os.environ.pop(CONFIG_VARIABLE, "")
    if not raw or build is None or len(raw) > 8192:
        return None
    try:
        config = ManagedUpdatesConfig.model_validate_json(raw)
        installation = Path(config.install)
        if not installation.is_absolute():
            return None
        key = config.trusted_key()
        activation = CoreActivation(installation, data, key, build.platform)
        status = activation.status()
        active = status.pending if status.phase == "trial" and status.pending else status.active
        checked, _ = activation.identity(active)
        if (checked.version, checked.channel, checked.source_commit) != (
            build.version,
            build.channel,
            build.source_commit,
        ):
            return None
        source = config.locator()
        checks = CoreUpdateChecks(
            activation.install / "core-check.json",
            key,
            source.manifest,
            build.version,
            build.channel,
            build.platform,
        )
    except OSError, ValidationError, CoreReleaseError:
        return None

    def enabled() -> bool:
        try:
            return settings.read().core.check_for_updates
        except OSError, ValidationError:
            return False

    return CoreUpdates(activation, checks, source, enabled)
