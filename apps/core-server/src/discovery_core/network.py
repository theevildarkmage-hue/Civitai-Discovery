"""Exact-origin and listener policy. No forwarded-header trust."""

import re
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlsplit


def validate_port(port: int) -> int:
    if type(port) is not int or not 1024 <= port <= 65535 or port == 8765:
        raise ValueError(
            "Choose a port from 1024 to 65535 other than the reserved OAuth port 8765."
        )
    return port


@dataclass(frozen=True)
class NetworkPolicy:
    hosts: frozenset[str]
    origins: frozenset[str]
    mode: Literal["loopback", "proxy", "tls"]
    bind_host: str

    def sharing(self) -> dict[str, str | None]:
        # An exact configured origin only. Never enumerate network adapters or
        # derive an outward address from an incoming header.
        origin = (
            next(iter(self.origins)) if self.mode != "loopback" and len(self.origins) == 1 else None
        )
        if origin is not None:
            name = urlsplit(origin).hostname
            local = name is None or name == "localhost" or name.endswith(".localhost")
            if not local and name is not None:
                try:
                    address = ip_address(name)
                    local = address.is_loopback or address.is_unspecified
                except ValueError:
                    local = name.startswith("127.")
            if local:
                origin = None
        return {"mode": self.mode, "shareOrigin": origin}

    @classmethod
    def loopback(cls, port: int) -> NetworkPolicy:
        validate_port(port)
        hosts = frozenset({f"localhost:{port}", f"127.0.0.1:{port}"})
        return cls(hosts, frozenset(f"http://{host}" for host in hosts), "loopback", "127.0.0.1")

    @classmethod
    def remote(cls, origin: str, *, tls: bool, port: int) -> NetworkPolicy:
        validate_port(port)
        parsed = urlsplit(origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", parsed.hostname) is None
            or parsed.netloc.endswith(":")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or any(c.isspace() for c in origin)
            or any(c in origin for c in "\\%?#")
        ):
            raise ValueError("Choose an HTTPS origin without a path, credentials or fragment.")
        public_port = parsed.port
        if public_port == 0:
            raise ValueError("Public port must be nonzero.")
        expected_port = 443 if public_port is None else public_port
        if tls and expected_port != port:
            raise ValueError("The HTTPS origin must match the direct TLS listener port.")
        authority = parsed.netloc.lower()
        if authority.endswith(":443"):
            authority = authority[:-4]
        return cls(
            frozenset({authority}),
            frozenset({f"https://{authority}"}),
            "tls" if tls else "proxy",
            "0.0.0.0" if tls else "127.0.0.1",  # noqa: S104 - opt-in direct TLS only
        )
