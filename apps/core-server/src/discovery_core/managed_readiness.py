"""Private, inherited child-to-launcher startup notification. No web capability."""

import os
import re
import socket
import sys
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from .core_release import PRECEDENCE, CoreReleaseError, version_key
from .core_update_stage import IDENTITY_FILE, MAX_IDENTITY, InstallIdentity

BOOT_VARIABLE = "DISCOVERY_MANAGED_BOOT"
BOOT_PREFIX = b"Discovery owned listener ready "


def inherited_nonce() -> str | None:
    token = os.environ.get(BOOT_VARIABLE, "")
    return token if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else None


def managed_build() -> InstallIdentity | None:
    if not getattr(sys, "frozen", False) or inherited_nonce() is None:
        return None
    identity = Path(sys.executable).parent.parent / IDENTITY_FILE
    try:
        with identity.open("rb") as handle:
            raw = handle.read(MAX_IDENTITY + 1)
        if len(raw) <= MAX_IDENTITY:
            build = InstallIdentity.model_validate_json(raw)
            stable = version_key(build.version)[3] == PRECEDENCE[None]
            if build.tag == f"v{build.version}" and stable == (build.channel == "stable"):
                return build
    except OSError, ValidationError, CoreReleaseError:
        pass
    return None


class ReadyServer(uvicorn.Server):
    recovery_only = False

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        if not self.started or self.should_exit:
            return
        token = inherited_nonce()
        os.environ.pop(BOOT_VARIABLE, None)
        stream = getattr(sys.stdout, "buffer", None)
        if stream is not None and token is not None:
            mode = b"recovery " if self.recovery_only else b"normal "
            stream.write(BOOT_PREFIX + mode + token.encode("ascii") + b"\n")
            stream.flush()
