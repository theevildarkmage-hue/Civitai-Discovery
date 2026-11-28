"""Atomic installation, upgrade/rollback and namespace custody."""

import base64
import binascii
import threading
import uuid
from pathlib import Path
from typing import Annotated, Callable, Literal

from pydantic import Field, ValidationError

from .app_catalog import CAP, AppCatalog
from .module_contracts import (
    OFFICIAL_MANIFESTS,
    AppId,
    ModulePackage,
    ModulePreferences,
    Spec,
    manifest_digest,
    official_manifest,
)
from .modules import MAX_PACKAGES, ModuleRegistry
from .package_format import PackageError, ReleaseReader, verify_package
from .state import atomic_write

SHA = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RESERVED = {"con", "prn", "aux", "nul", *(f"{x}{n}" for x in ("com", "lpt") for n in range(1, 10))}


class Version(Spec):
    manifest: ModulePackage
    sha256: SHA
    source: Annotated[str, Field(max_length=512)]
    reviewed: bool = False


class Installation(Spec):
    current: Version
    previous: Version | None = None
    pending: Version | None = None
    automatic: bool = False
    checked_at: Annotated[int, Field(ge=0)] = 0
    generation: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] = Field(
        default_factory=lambda: uuid.uuid4().hex
    )


class Revocations(Spec):
    digests: frozenset[SHA] = Field(default_factory=frozenset, max_length=4096)
    manifests: frozenset[SHA] = Field(default_factory=frozenset, max_length=4096)


class PackageAction(Spec):
    op: Literal[
        "install",
        "reviewed-install",
        "rollback",
        "uninstall",
        "purge",
        "auto-update",
        "apply-staged",
    ]
    app: AppId | None = None
    url: Annotated[str, Field(max_length=512)] | None = None
    sha256: SHA | None = None
    package: Annotated[str, Field(max_length=88_000)] | None = None
    confirmation: Annotated[str, Field(max_length=64)] | None = None
    independent_override: bool = False
    automatic: bool | None = None


def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(n) for n in v.split("."))


class PackageManager:
    def __init__(
        self,
        root: Path,
        registry: ModuleRegistry,
        reader: ReleaseReader | None = None,
        catalog: AppCatalog | None = None,
    ):
        self.root = root / "installed-packages"
        self.registry = registry
        self.reader = reader or ReleaseReader()
        self.catalog = catalog
        self.installed: dict[str, Installation] = {}
        self.retained: set[str] = set()
        self.checking = threading.Lock()
        self.revocation_file = root / "module-revocations.json"
        self.revocation_mirror = root / "module-revocations.mirror.json"
        self.revocation_marker = root / "module-revocations.initialized"
        self.provenance = root / "package-provenance"
        self.revocations: Revocations | None = self._recover_revocations()
        self._load()
        self.registry.policy = self.allowed

    def allowed(self, app: str) -> bool:
        with self.registry.lock:
            item = self.installed.get(app)
            if item is None:
                return True
            try:
                self._revocation_check(item.current.sha256, item.current.manifest)
            except PackageError:
                return False
            return True

    @staticmethod
    def _read_revocations(path: Path) -> Revocations | None:
        if path.is_symlink() or path.is_junction():
            return None
        try:
            with path.open("rb") as handle:
                raw = handle.read(640 * 1024 + 1)
            if len(raw) > 640 * 1024:
                return None
            state = Revocations.model_validate_json(raw)
            return state if state.model_fields_set == {"digests", "manifests"} else None
        except OSError, ValueError:
            return None

    def _persist_revocations(self, record: Revocations) -> None:
        for path in (self.revocation_mirror, self.revocation_file, self.revocation_marker):
            if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_file()):
                raise PackageError("Local security revocations could not be saved.")
        payload = record.model_dump_json()
        try:
            for path in (self.revocation_mirror, self.revocation_file):
                previous = self._read_revocations(path)
                if previous == record:
                    continue
                if path.exists() and previous is None:
                    path.replace(path.with_name(f"{path.name}.retained-{uuid.uuid4().hex}"))
                atomic_write(path, payload)
            if not self.revocation_marker.exists():
                atomic_write(self.revocation_marker, "v1")
        except OSError:
            raise PackageError("Local security revocations could not be saved.") from None

    def _recover_revocations(self) -> Revocations | None:
        primary = self._read_revocations(self.revocation_file)
        mirror = self._read_revocations(self.revocation_mirror)
        if (
            primary is None
            and mirror is None
            and any(
                path.exists() or path.is_symlink() or path.is_junction()
                for path in (self.revocation_file, self.revocation_mirror, self.revocation_marker)
            )
        ):
            return None
        try:
            record = Revocations(
                digests=(primary or Revocations()).digests | (mirror or Revocations()).digests,
                manifests=(primary or Revocations()).manifests
                | (mirror or Revocations()).manifests,
            )
            self._persist_revocations(record)
        except PackageError, ValueError:
            return None
        return record

    def _revocation_check(self, digest: str, spec: ModulePackage | None = None) -> None:
        with self.registry.lock:
            prior = self.revocations
            if prior is None:
                raise PackageError("Local security revocations could not be verified.")
            digests = prior.digests | (
                self.catalog.security_revocations() if self.catalog else frozenset()
            )
            manifests = prior.manifests | {
                manifest_digest(version.manifest)
                for item in self.installed.values()
                for version in (item.current, item.previous, item.pending)
                if version and version.sha256 in digests
            }
            if digests != prior.digests or manifests != prior.manifests:
                try:
                    record = Revocations(digests=digests, manifests=manifests)
                    self._persist_revocations(record)
                except OSError, ValueError:
                    raise PackageError("Local security revocations could not be saved.") from None
                self.revocations = record
            if digest in digests or spec is not None and manifest_digest(spec) in manifests:
                raise PackageError("This package has been revoked for security reasons.")

    def _check_digest(
        self, digest: str, *, independent_override: bool, manifest: ModulePackage | None = None
    ) -> None:
        self._revocation_check(digest, manifest)
        current = self.catalog.scan() if self.catalog else None
        if current and digest in current.revoked:
            raise PackageError("This package has been revoked for security reasons.")
        if current and digest in current.withdrawn and not independent_override:
            raise PackageError(
                "This package lost review status. Independent installation requires explicit confirmation."
            )

    def _path(self, name: str) -> Path:
        if name in RESERVED:
            raise PackageError("The package identifier is reserved.")
        return self.root / (name + ".json")

    def _load(self) -> None:
        from itertools import islice

        with self.registry.lock:
            if self.root.is_symlink() or self.root.is_junction():
                raise PackageError("The installation directory is not a regular directory.")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            for path in islice(self.root.iterdir(), 2 * MAX_PACKAGES):
                if path.is_symlink() or not path.is_file():
                    continue
                if path.suffix == ".retained" and path.stat().st_size <= 64:
                    name = path.read_text(encoding="ascii", errors="replace").strip()
                    if path.stem == name:
                        self.retained.add(name)
                    continue
                if path.suffix != ".json" or len(self.registry.packages) >= MAX_PACKAGES:
                    continue
                try:
                    with path.open("rb") as file:
                        raw = file.read(3 * 48 * 1024 + 4_097)
                    if len(raw) > 3 * 48 * 1024 + 4_096:
                        raise PackageError("Installation record exceeded its limit.")
                    record = Installation.model_validate_json(raw)
                    name = record.current.manifest.id
                    if (
                        self._path(name) != path
                        or name in self.registry.packages
                        or (record.previous and record.previous.manifest.id != name)
                        or (record.pending and record.pending.manifest.id != name)
                    ):
                        raise PackageError("Installation record identity did not match.")
                    self._require_official_provenance(record.current)
                    self._remember(record)
                except OSError, PackageError, ValidationError:
                    self.registry.rejected += 1
            self.retained.difference_update(self.installed)

    def _remember(self, record: Installation) -> None:
        spec = record.current.manifest
        self.installed[spec.id] = record
        self.registry.packages[spec.id] = spec
        self.registry.bindings[spec.id] = record.generation
        self.registry.settings.schemas[spec.id] = ModulePreferences
        self.retained.discard(spec.id)
        self.registry.restore_approval(spec.id)

    def listing(self) -> dict[str, object]:
        with self.registry.lock:
            return {
                "installed": [
                    {
                        "id": key,
                        "name": item.current.manifest.name,
                        "version": item.current.manifest.version,
                        "sha256": item.current.sha256,
                        "source": item.current.source,
                        "reviewed": item.current.reviewed and self.is_reviewed(item.current),
                        "rollback": item.previous is not None,
                        "automatic": item.automatic,
                        "stagedVersion": item.pending.manifest.version if item.pending else None,
                    }
                    for key, item in sorted(self.installed.items())
                ],
                "retained": sorted(self.retained),
                "securityState": "unavailable" if self.revocations is None else "verified-local",
                "catalog": self.catalog.listing()
                if self.catalog
                else {"available": False, "releases": []},
            }

    def is_reviewed(self, version: Version) -> bool:
        if not self.catalog:
            return False
        try:
            match = self.catalog.release(version.manifest.id)
        except PackageError:
            return False
        return match.sha256 == version.sha256 and match.version == version.manifest.version

    def _require_official_provenance(self, version: Version) -> None:
        spec = version.manifest
        if spec.id in OFFICIAL_MANIFESTS and not (
            official_manifest(spec) or self._has_proof(version)
        ):
            raise PackageError("This application identifier is reserved for a verified release.")

    def _has_proof(self, version: Version) -> bool:
        if not version.reviewed or self.catalog is None:
            return False
        receipt = self.provenance / (version.sha256 + ".json")
        if any(path.is_symlink() or path.is_junction() for path in (self.provenance, receipt)):
            return False
        try:
            with receipt.open("rb") as handle:
                encoded, envelope = handle.read(CAP + 88_001).split(b"\n", 1)
            payload = base64.b64decode(encoded, validate=True)
            spec = version.manifest
            return (
                self.catalog.recognizes_provenance(
                    envelope.rstrip(b"\n"), spec.id, spec.version, version.sha256
                )
                and verify_package(payload, version.sha256) == spec
            )
        except OSError, ValueError, PackageError:
            return False

    def _remember_proof(self, version: Version, payload: bytes) -> None:
        spec = version.manifest
        if spec.id not in OFFICIAL_MANIFESTS or official_manifest(spec):
            return
        if not version.reviewed or self.catalog is None:
            raise PackageError("This application identifier is reserved for a verified release.")
        envelope = self.catalog.release_proof(spec.id, spec.version, version.sha256)
        receipt = self.provenance / (version.sha256 + ".json")
        if any(path.is_symlink() or path.is_junction() for path in (self.provenance, receipt)):
            raise PackageError("Package provenance storage is not a regular file.")
        atomic_write(receipt, base64.b64encode(payload).decode("ascii") + "\n" + envelope.strip())

    def install(
        self,
        data: bytes,
        digest: str,
        source: str,
        *,
        expected: tuple[str, str] | None = None,
        reviewed: bool = False,
        independent_override: bool = False,
    ) -> str:
        spec = verify_package(data, digest)
        name = spec.id
        if expected is not None and expected != (name, spec.version):
            raise PackageError("Package does not match the reviewed release.")
        with self.registry.lock:
            self._check_digest(
                digest, independent_override=independent_override and not reviewed, manifest=spec
            )
            old = self.installed.get(name)
            path = self._path(name)
            if name in self.registry.packages and old is None:
                raise PackageError("A local development app already uses this identifier.")
            if old is not None:
                if old.current.sha256 == digest:
                    return name
                if version_key(spec.version) <= version_key(old.current.manifest.version):
                    raise PackageError("Updates must have a newer version; use Rollback to revert.")
            elif len(self.registry.packages) >= MAX_PACKAGES:
                raise PackageError("The installation has reached its app limit.")
            if path.is_symlink():
                raise PackageError("Refusing to replace an unsafe package entry.")
            record = Installation(
                current=Version(manifest=spec, sha256=digest, source=source, reviewed=reviewed),
                previous=old.current if old else None,
                automatic=bool(reviewed and old and old.automatic),
            )
            self._remember_proof(record.current, data)
            self._require_official_provenance(record.current)
            atomic_write(path, record.model_dump_json())
            self._remember(record)
            return name

    def rollback(self, app: str) -> None:
        with self.registry.lock:
            current = self.installed.get(app)
            if current is None or current.previous is None:
                raise PackageError("No rollback is retained for this app.")
            record = Installation(current=current.previous, previous=current.current)
            self._require_official_provenance(record.current)
            self._check_digest(
                record.current.sha256,
                manifest=record.current.manifest,
                independent_override=not record.current.reviewed,
            )
            atomic_write(self._path(app), record.model_dump_json())
            self._remember(record)

    def set_auto(self, app: str, enabled: bool | None) -> None:
        with self.registry.lock:
            record = self.installed.get(app)
            if record is None or enabled is None or (enabled and not record.current.reviewed):
                raise PackageError(
                    "Automatic staging is available only for signed reviewed releases."
                )
            updated = record.model_copy(update={"automatic": enabled, "checked_at": 0})
            atomic_write(self._path(app), updated.model_dump_json())
            self.installed[app] = updated

    def stage_updates(self, now: int, authorized: Callable[[], bool]) -> int:
        catalog = self.catalog
        if catalog is None or not self.checking.acquire(blocking=False):
            return 0
        try:
            with self.registry.lock:
                if self.registry.recovery.load().safe_mode:
                    return 0
                eligible = next(
                    (
                        (app, item)
                        for app, item in sorted(
                            self.installed.items(), key=lambda pair: pair[1].checked_at
                        )
                        if item.automatic
                        and item.pending is None
                        and now >= item.checked_at + 86_400
                        and self.allowed(app)
                    ),
                    None,
                )
            if eligible is None or not authorized():
                return 0
            app, previous = eligible
            with self.registry.lock:
                if self.installed.get(app) != previous:
                    return 0
                checked = previous.model_copy(update={"checked_at": now})
                atomic_write(self._path(app), checked.model_dump_json())
                self.installed[app] = checked
            try:
                offer = catalog.release(app)
                if version_key(offer.version) <= version_key(checked.current.manifest.version):
                    return 0
                payload = self.reader.read(offer.url)
                manifest = verify_package(payload, offer.sha256)
                if (manifest.id, manifest.version) != (app, offer.version):
                    return 0
                pending = Version(
                    manifest=manifest, sha256=offer.sha256, source=offer.url, reviewed=True
                )
                self._revocation_check(pending.sha256, pending.manifest)
                self._remember_proof(pending, payload)
            except PackageError:
                return 0
            with self.registry.lock:
                if (
                    self.installed.get(app) != checked
                    or self.registry.recovery.load().safe_mode
                    or not self.allowed(app)
                    or not self.is_reviewed(pending)
                ):
                    return 0
                staged = checked.model_copy(update={"pending": pending})
                atomic_write(self._path(app), staged.model_dump_json())
                self.installed[app] = staged
                return 1
        finally:
            self.checking.release()

    def apply_staged(self, app: str) -> None:
        with self.registry.lock:
            current = self.installed.get(app)
            if current is None or current.pending is None or not self.is_reviewed(current.pending):
                raise PackageError("No currently approved staged release is available.")
            self._revocation_check(current.pending.sha256, current.pending.manifest)
            record = Installation(
                current=current.pending,
                previous=current.current,
                automatic=current.automatic,
                checked_at=current.checked_at,
            )
            self._require_official_provenance(record.current)
            atomic_write(self._path(app), record.model_dump_json())
            self._remember(record)

    def uninstall(self, app: str) -> None:
        with self.registry.lock:
            if app not in self.installed:
                raise PackageError("App is not installed.")
            if self.revocations is not None:
                self._revocation_check("")
            self.registry.revoke_approval(app)
            atomic_write(self.root / (app + ".retained"), app)
            self._path(app).unlink()
            self.registry.packages.pop(app)
            self.registry.bindings.pop(app, None)
            self.registry.settings.schemas.pop(app, None)
            self.installed.pop(app)
            self.retained.add(app)

    def purge(self, app: str, confirmation: str | None) -> None:
        with self.registry.lock:
            if app not in self.retained or app in self.registry.packages or confirmation != app:
                raise PackageError(
                    "Confirm the exact uninstalled app identifier to delete its settings."
                )
            self.registry.settings.remove_module(app)
            (self.root / (app + ".retained")).unlink()
            self.retained.remove(app)

    def perform(self, action: PackageAction) -> dict[str, object]:
        if action.op == "reviewed-install":
            if self.catalog is None or not action.app:
                raise PackageError("Reviewed catalog is unavailable.")
            release = self.catalog.release(action.app)
            self.install(
                self.reader.read(release.url),
                release.sha256,
                release.url,
                expected=(release.app, release.version),
                reviewed=True,
            )
        elif action.op == "install":
            if action.sha256 is None or bool(action.url) == bool(action.package):
                raise PackageError("Choose one package source and supply its SHA-256.")
            self._check_digest(action.sha256, independent_override=action.independent_override)
            if action.url is not None:
                data, source = self.reader.read(action.url), action.url
            else:
                try:
                    data = base64.b64decode(action.package or "", validate=True)
                except binascii.Error:
                    raise PackageError("Package upload is not valid.") from None
                source = "local file"
            self.install(
                data, action.sha256, source, independent_override=action.independent_override
            )
        elif action.app is None:
            raise PackageError("Select an app.")
        elif action.op == "rollback":
            self.rollback(action.app)
        elif action.op == "uninstall":
            self.uninstall(action.app)
        elif action.op == "auto-update":
            self.set_auto(action.app, action.automatic)
        elif action.op == "apply-staged":
            self.apply_staged(action.app)
        else:
            self.purge(action.app, action.confirmation)
        return self.listing()
