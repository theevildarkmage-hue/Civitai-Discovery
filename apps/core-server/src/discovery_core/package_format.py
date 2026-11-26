"""Prebuilt .cadapp ZIP validation and pinned public GitHub release reads."""

import hashlib
import hmac
import io
import re
import stat
import time
import zipfile
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from .module_contracts import ModulePackage

MAX_ARCHIVE = 64 * 1024
MAX_MANIFEST = 48 * 1024
DIGEST = re.compile(r"[a-f0-9]{64}")
RELEASE = re.compile(
    r"https://github\.com/[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,98}"
    r"/releases/download/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}\.cadapp",
)
RELEASE_CDN = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})


class PackageError(ValueError):
    pass


def verify_package(data: bytes, digest: str) -> ModulePackage:
    if not DIGEST.fullmatch(digest) or len(data) > MAX_ARCHIVE:
        raise PackageError("Provide a bounded .cadapp archive and valid SHA-256.")
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
        raise PackageError("Package checksum did not match.")
    try:
        with zipfile.ZipFile(io.BytesIO(data), allowZip64=False) as archive:
            members = archive.infolist()
            if len(members) != 1:
                raise PackageError("A package must contain exactly one app.json entry.")
            member = members[0]
            file_type = stat.S_IFMT(member.external_attr >> 16)
            if (
                member.orig_filename != "app.json"
                or member.filename != "app.json"
                or file_type not in (0, stat.S_IFREG)
                or member.flag_bits & 1
                or member.is_dir()
                or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not 0 < member.file_size <= MAX_MANIFEST
                or member.compress_size > MAX_ARCHIVE
            ):
                raise PackageError("Package entry is not a bounded regular app.json file.")
            with archive.open(member) as record:
                manifest = record.read(MAX_MANIFEST + 1)
            if len(manifest) != member.file_size:
                raise PackageError("Package manifest has an invalid size.")
            return ModulePackage.model_validate_json(manifest)
    except zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, ValidationError:
        raise PackageError("Package format or SDK compatibility is invalid.") from None


def approved_release(url: str) -> bool:
    if len(url) > 512 or RELEASE.fullmatch(url) is None:
        return False
    components = urlsplit(url).path.split("/")
    return all(part not in (".", "..") for part in components)


def approved_asset(url: str) -> bool:
    if not 1 <= len(url) <= 6_000 or any(ord(c) < 33 for c in url) or "\\" in url:
        return False
    try:
        target = urlsplit(url)
        return (
            target.scheme == "https"
            and target.netloc in RELEASE_CDN
            and not target.fragment
            and target.path.startswith("/")
            and "//" not in target.path
        )
    except ValueError:
        return False


class ReleaseReader:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def read(self, url: str) -> bytes:
        if not approved_release(url):
            raise PackageError("Use an exact HTTPS GitHub release .cadapp asset URL.")
        deadline = time.monotonic() + 20
        headers = {"Accept": "application/octet-stream", "Accept-Encoding": "identity"}
        try:
            with httpx.Client(
                timeout=6,
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                for hop in range(2):
                    with client.stream("GET", url, headers=headers) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            target = response.headers.get("Location", "")
                            if hop != 0 or not approved_asset(target):
                                raise PackageError("Release redirect destination is not approved.")
                            url = target
                            continue
                        if (
                            response.status_code != 200
                            or response.headers.get("Content-Encoding", "identity") != "identity"
                        ):
                            raise PackageError("The public release asset could not be downloaded.")
                        length = response.headers.get("Content-Length")
                        if length is not None and (
                            not re.fullmatch(r"[0-9]{1,7}", length) or int(length) > MAX_ARCHIVE
                        ):
                            raise PackageError("The release asset exceeds the archive limit.")
                        payload = bytearray()
                        for chunk in response.iter_bytes(4096):
                            if (
                                time.monotonic() > deadline
                                or len(payload) + len(chunk) > MAX_ARCHIVE
                            ):
                                raise PackageError("The release asset exceeds its download budget.")
                            payload.extend(chunk)
                        return bytes(payload)
        except httpx.HTTPError:
            raise PackageError("The public release asset could not be downloaded.") from None
        raise PackageError("The public release asset could not be downloaded.")
