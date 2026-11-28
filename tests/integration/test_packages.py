import base64
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery_core import app_catalog, app_packages
from discovery_core.app_catalog import AppCatalog
from discovery_core.app_packages import PackageAction, PackageManager
from discovery_core.catalog_wire import CatalogWire
from discovery_core.module_contracts import ModuleCommand
from discovery_core.modules import ModuleRegistry, ModuleUnavailable
from discovery_core.package_format import PackageError, ReleaseReader, verify_package
from discovery_core.state import Recovery, SettingsStore

URL = "https://github.com/example-org/example-app/releases/download/v1.0.0/example-app.cadapp"
CDN = "https://release-assets.githubusercontent.com/example/asset?signature=synthetic"


def archive(
    name: str = "app.json",
    *,
    version: str = "1.0.0",
    permissions: tuple[str, ...] = ("settings.write",),
    app_id: str = "demo-app",
    symlink: bool = False,
    sdk: int = 1,
) -> bytes:
    manifest = {
        "sdk": sdk,
        "id": app_id,
        "name": "Demo App",
        "version": version,
        "summary": "Synthetic fixture.",
        "permissions": permissions,
        "screen": [{"kind": "text", "title": "Demo", "body": "No executable content."}],
    }
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as container:
        info = zipfile.ZipInfo(name)
        info.external_attr = (0o120777 if symlink else 0o100644) << 16
        container.writestr(info, json.dumps(manifest))
    return payload.getvalue()


def installed(
    root: Path, reader: ReleaseReader | None = None, catalog: AppCatalog | None = None
) -> PackageManager:
    return PackageManager(
        root,
        ModuleRegistry(
            root, SettingsStore(root / "settings.json"), Recovery(root / "boot.json"), lambda _: []
        ),
        reader=reader,
        catalog=catalog,
    )


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_archive_requires_canonical_regular_compatible_payload() -> None:
    assert verify_package(archive(), sha(archive())).id == "demo-app"
    for sample in (
        archive("../app.json"),
        archive("/app.json"),
        archive("more/app.json"),
        archive(symlink=True),
        archive(sdk=2),
        b"not zip",
        b"x" * 65_537,
    ):
        with pytest.raises(PackageError):
            verify_package(sample, sha(sample))
    with pytest.raises(PackageError, match="checksum"):
        verify_package(archive(), "a" * 64)


def test_official_identifiers_reject_independent_lookalikes(tmp_path: Path) -> None:
    manager = installed(tmp_path)
    for app_id in ("my-profile", "community", "daily-gallery", "time-machine", "field-notes"):
        impostor = archive(app_id=app_id)
        with pytest.raises(PackageError, match="reserved"):
            manager.install(impostor, sha(impostor), URL, independent_override=True)
        assert app_id not in manager.installed
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as asset:
            asset.writestr("app.json", Path("modules", app_id, "app.json").read_bytes())
        payload = package.getvalue()
        assert manager.install(payload, sha(payload), URL) == app_id
    assert set(installed(tmp_path).installed) == set(manager.installed)


def test_reserved_platform_names_cannot_be_installed_as_packages(tmp_path: Path) -> None:
    manager = installed(tmp_path)
    for reserved in ("core", "system", "settings", "storage", "diagnostics"):
        data = archive(app_id=reserved)
        with pytest.raises(PackageError):
            manager.install(data, sha(data), "local file")
    assert not manager.installed and not manager.registry.active


def test_uninstall_removes_persisted_approval_before_retaining_settings(tmp_path: Path) -> None:
    manager = installed(tmp_path)
    data = archive()
    ident = manager.install(data, sha(data), "local file")
    manager.registry.apply(ModuleCommand(op="enable", app=ident, permissions=("settings.write",)))
    assert ident in json.loads(manager.registry.activation.read_text(encoding="utf-8"))
    manager.uninstall(ident)
    assert ident not in manager.registry.active
    assert ident not in json.loads(manager.registry.activation.read_text(encoding="utf-8"))
    assert ident in installed(tmp_path).retained


def test_release_reader_does_not_use_credentials_or_arbitrary_redirect() -> None:
    seen: list[str] = []
    payload = archive()

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        seen.append(str(request.url))
        if str(request.url) == URL:
            return httpx.Response(302, headers={"Location": CDN})
        assert str(request.url) == CDN
        return httpx.Response(200, content=payload)

    reader = ReleaseReader(httpx.MockTransport(upstream))
    assert reader.read(URL) == payload and seen == [URL, CDN]
    with pytest.raises(PackageError):
        reader.read("https://elsewhere.invalid/example-app.cadapp")
    with pytest.raises(PackageError, match="redirect"):
        ReleaseReader(
            httpx.MockTransport(
                lambda _: httpx.Response(
                    302,
                    headers={"Location": "https://elsewhere.invalid/path"},
                )
            )
        ).read(URL)


def test_update_rollback_disable_and_reinstall_keep_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = installed(tmp_path)
    data, update = archive(), archive(version="1.1.0")
    app_id = manager.install(data, sha(data), "local file")
    registry = manager.registry
    registry.apply(ModuleCommand(op="enable", app=app_id, permissions=("settings.write",)))
    registry.apply(ModuleCommand(op="settings", app=app_id, compact=True))
    assert registry.screen(app_id)["compact"] is True

    def disk_failure(path: Path, value: str) -> None:
        raise OSError("Synthetic write failure")

    with monkeypatch.context() as change:
        change.setattr("discovery_core.app_packages.atomic_write", disk_failure)
        with pytest.raises(OSError):
            manager.install(update, sha(update), URL)
    assert registry.screen(app_id)["compact"]
    assert manager.installed[app_id].current.manifest.version == "1.0.0"
    manager.install(update, sha(update), URL)
    with pytest.raises(ModuleUnavailable):
        registry.screen(app_id)
    manager.rollback(app_id)
    assert manager.installed[app_id].current.manifest.version == "1.0.0"
    with pytest.raises(ModuleUnavailable):
        registry.screen(app_id)
    restarted = installed(tmp_path)
    assert restarted.installed[app_id].current.manifest.version == "1.0.0"
    assert restarted.registry.settings.read().modules[app_id]["compact"]
    restarted.uninstall(app_id)
    assert restarted.registry.settings.read().modules[app_id]["compact"]
    restarted.install(data, sha(data), "local file")
    assert restarted.registry.settings.read().modules[app_id]["compact"]
    restarted.uninstall(app_id)
    with pytest.raises(PackageError):
        restarted.purge(app_id, "another")
    restarted.purge(app_id, app_id)
    assert restarted.registry.settings.read().modules == {}


def signed(source: Path, signer: Ed25519PrivateKey, body: dict[str, object]) -> None:
    data = json.dumps(body, separators=(",", ":")).encode()
    source.write_text(
        json.dumps(
            {
                "payload": base64.b64encode(data).decode(),
                "signature": base64.b64encode(signer.sign(data)).decode(),
            }
        ),
        encoding="utf-8",
    )


def test_verified_replacement_cannot_reinstall_an_old_or_rewritten_version(
    tmp_path: Path,
) -> None:
    manager = installed(tmp_path)
    update = archive(version="2.0.0")
    manager.install(update, sha(update), "local file")
    for denied in (archive(version="1.0.0"), archive(version="2.0.0", permissions=())):
        with pytest.raises(PackageError, match="newer version"):
            manager.install(denied, sha(denied), "local file")
        assert manager.installed["demo-app"].current.sha256 == sha(update)
    assert installed(tmp_path).installed["demo-app"].current.sha256 == sha(update)


def test_catalog_rejects_signed_replay_and_a_shrunken_revocation_set(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    source = tmp_path / "signed-catalog.json"
    receipt = tmp_path / "catalog-receipt.json"
    manager = AppCatalog(None, receipt, key.public_key().public_bytes_raw())
    first, second, third = (base * 64 for base in ("a", "b", "c"))
    payload = {
        "version": 1,
        "issued_at": now - 20,
        "expires_at": now + 300,
        "releases": [],
        "revoked": [first, second],
    }
    signed(source, key, payload)
    assert manager.accept(source.read_bytes())
    verified = receipt.read_bytes()
    for altered in (
        {**payload, "issued_at": now - 30, "revoked": [first, second, third]},
        {**payload, "issued_at": now - 10, "revoked": [first]},
    ):
        signed(source, key, altered)
        assert not manager.accept(source.read_bytes())
        assert manager.security_revocations() == frozenset({first, second})
        assert receipt.read_bytes() == verified


def test_signed_catalog_reviews_withdrawals_revocations_and_outage(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    source, receipt = tmp_path / "catalog.json", tmp_path / "receipt.json"
    data = archive()
    digest = sha(data)
    row = {"app": "demo-app", "name": "Demo App", "version": "1.0.0", "url": URL, "sha256": digest}
    snapshot: dict[str, object] = {
        "version": 1,
        "issued_at": now - 10,
        "expires_at": now + 300,
        "releases": [row],
    }
    signed(source, key, snapshot)
    catalog = AppCatalog(source, receipt, key.public_key().public_bytes_raw())
    reader = ReleaseReader(httpx.MockTransport(lambda _: httpx.Response(200, content=data)))
    manager = installed(tmp_path, reader, catalog)
    manager.perform(PackageAction(op="reviewed-install", app="demo-app"))
    assert manager.is_reviewed(manager.installed["demo-app"].current)

    # A valid withdrawal removes the review, but owners can explicitly install independently.
    signed(source, key, {**snapshot, "issued_at": now - 5, "withdrawn": [digest]})
    catalog.scanned = -100.0
    manager.uninstall("demo-app")
    with pytest.raises(PackageError):
        manager.install(data, digest, URL)
    manager.install(data, digest, URL, independent_override=True)
    assert not manager.is_reviewed(manager.installed["demo-app"].current)
    manager.registry.apply(
        ModuleCommand(op="enable", app="demo-app", permissions=("settings.write",))
    )

    # A security revocation blocks that digest even if the user requests independent override.
    signed(source, key, {**snapshot, "issued_at": now - 2, "revoked": [digest]})
    catalog.scanned = -100.0
    with pytest.raises(ModuleUnavailable):
        manager.registry.screen("demo-app")
    source.write_text("unavailable", encoding="utf-8")
    recovered = AppCatalog(source, receipt, key.public_key().public_bytes_raw())
    restarted = installed(tmp_path, reader, recovered)
    assert not restarted.allowed("demo-app")
    with pytest.raises(PackageError, match="revoked"):
        restarted.install(data, digest, URL, independent_override=True)
    assert (
        AppCatalog(
            source, receipt, Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        ).listing()["available"]
        is False
    )


def test_known_revocation_survives_repacking_and_loss_of_the_catalog_receipt(
    tmp_path: Path,
) -> None:
    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    data = archive()
    digest = sha(data)
    repacked = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as original,
        zipfile.ZipFile(repacked, "w", compression=zipfile.ZIP_DEFLATED) as replacement,
    ):
        replacement.writestr("app.json", original.read("app.json"))
    alternate = repacked.getvalue()
    assert sha(alternate) != digest
    source, receipt = tmp_path / "catalog.json", tmp_path / "receipt.json"
    catalog = AppCatalog(source, receipt, key.public_key().public_bytes_raw())
    manager = installed(tmp_path, catalog=catalog)
    manager.install(data, digest, URL)
    manager.registry.apply(
        ModuleCommand(op="enable", app="demo-app", permissions=("settings.write",))
    )
    signed(
        source,
        key,
        {
            "version": 1,
            "issued_at": now - 10,
            "expires_at": now + 300,
            "releases": [],
            "revoked": [digest],
        },
    )
    catalog.scanned = -100.0
    assert not manager.allowed("demo-app")
    receipt.unlink()
    restarted = installed(tmp_path)
    assert not restarted.allowed("demo-app")
    restarted.uninstall("demo-app")
    for raw in (data, alternate):
        with pytest.raises(PackageError, match="revoked"):
            restarted.install(raw, sha(raw), URL, independent_override=True)
    new = archive(version="1.1.0")
    assert restarted.install(new, sha(new), URL) == "demo-app"


def test_security_revocation_is_enforced_even_when_receipt_writes_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unwritable(_: Path, _contents: str) -> None:
        raise OSError("synthetic private write failure")

    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    package = archive()
    digest = sha(package)
    source, receipt = tmp_path / "catalog.json", tmp_path / "receipt.json"
    catalog = AppCatalog(None, receipt, key.public_key().public_bytes_raw())
    manager = installed(tmp_path, catalog=catalog)
    manager.install(package, digest, URL)
    signed(
        source,
        key,
        {
            "version": 1,
            "issued_at": now - 10,
            "expires_at": now + 300,
            "releases": [],
            "revoked": [digest],
        },
    )
    with monkeypatch.context() as fails:
        fails.setattr(app_catalog, "atomic_write", unwritable)
        fails.setattr(app_packages, "atomic_write", unwritable)
        assert not catalog.accept(source.read_bytes())
        assert not receipt.exists()
        assert not manager.allowed("demo-app")
        with pytest.raises(PackageError, match="could not be saved"):
            manager.install(package, digest, URL, independent_override=True)
    assert not manager.allowed("demo-app")
    assert manager.revocation_file.is_file()
    assert not installed(tmp_path).allowed("demo-app")


def test_revocation_state_repairs_one_failed_copy_and_never_forgets_a_known_deny(
    tmp_path: Path,
) -> None:
    manager = installed(tmp_path)
    first = archive()
    denied = sha(first)
    manager.install(first, denied, URL)
    prior = app_packages.Revocations(digests=frozenset({denied}))
    manager._persist_revocations(prior)
    broken = b"synthetic damaged revocation receipt"
    manager.revocation_file.write_bytes(broken)
    repaired = installed(tmp_path)
    assert repaired.listing()["securityState"] == "verified-local"
    assert repaired.revocation_file.read_bytes() == repaired.revocation_mirror.read_bytes()
    quarantined = list(tmp_path.glob("module-revocations.json.retained-*"))
    assert len(quarantined) == 1 and quarantined[0].read_bytes() == broken
    assert not repaired.allowed("demo-app")
    safe_copy = repaired.revocation_mirror.read_bytes()
    repaired.revocation_file.unlink()
    repaired.revocation_mirror.unlink()
    blocked = installed(tmp_path)
    assert blocked.listing()["securityState"] == "unavailable"
    assert not blocked.allowed("demo-app")
    with pytest.raises(PackageError, match="could not be verified"):
        blocked.install(first, denied, URL, independent_override=True)
    blocked.uninstall("demo-app")
    blocked.revocation_mirror.write_bytes(safe_copy)
    recovered = installed(tmp_path)
    with pytest.raises(PackageError, match="revoked"):
        recovered.install(first, denied, URL, independent_override=True)
    valid = archive(version="1.1.0")
    assert recovered.install(valid, sha(valid), URL) == "demo-app"


def test_signed_official_provenance_survives_an_absent_catalog_without_granting_new_review(
    tmp_path: Path,
) -> None:
    source, receipt = tmp_path / "catalog.json", tmp_path / "catalog-receipt.json"
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    package = archive(app_id="daily-gallery", version="9.1.0")
    digest = sha(package)
    now = int(time.time())
    signed(
        source,
        key,
        {
            "version": 1,
            "issued_at": now - 1,
            "expires_at": now + 120,
            "releases": [
                {
                    "app": "daily-gallery",
                    "name": "Fixture",
                    "version": "9.1.0",
                    "sha256": digest,
                    "url": URL,
                }
            ],
        },
    )
    manager = installed(tmp_path, catalog=AppCatalog(source, receipt, public))
    assert manager.install(package, digest, URL, reviewed=True) == "daily-gallery"
    source.unlink()
    receipt.unlink()
    restarted = installed(tmp_path, catalog=AppCatalog(None, receipt, public))
    assert restarted.allowed("daily-gallery") and "daily-gallery" in restarted.installed
    assert not restarted.is_reviewed(restarted.installed["daily-gallery"].current)
    local = tmp_path / "installed-packages/daily-gallery.json"
    forged = json.loads(local.read_text(encoding="utf-8"))
    forged["current"]["manifest"]["summary"] = "Not the reviewed summary"
    local.write_text(json.dumps(forged), encoding="utf-8")
    assert (
        "daily-gallery"
        not in installed(tmp_path, catalog=AppCatalog(None, receipt, public)).installed
    )


def test_catalog_poll_and_staged_update_remain_inactive_until_new_approval(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    source = tmp_path / "catalog.json"
    data, update = archive(), archive(version="1.2.0")
    row = {
        "app": "demo-app",
        "name": "Demo App",
        "version": "1.0.0",
        "url": URL,
        "sha256": sha(data),
    }
    body: dict[str, object] = {
        "version": 1,
        "issued_at": now - 10,
        "expires_at": now + 600,
        "releases": [row],
    }
    signed(source, key, body)
    calls: list[str] = []

    def published(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        calls.append(str(request.url))
        return httpx.Response(
            200, content=source.read_bytes(), headers={"ETag": '"' + "a" * 64 + '"'}
        )

    catalog = AppCatalog(None, tmp_path / "receipt.json", key.public_key().public_bytes_raw())
    remote = CatalogWire(
        "https://abcdefghijklmnopqrst.supabase.co/functions/v1/discovery-app-catalog",
        catalog,
        httpx.MockTransport(published),
    )
    assert remote.refresh(lambda: True)
    assert not remote.refresh(lambda: True)
    assert len(calls) == 1
    new_url = URL.replace("v1.0.0", "v1.2.0")
    reader = ReleaseReader(
        httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                content=update if str(request.url) == new_url else data,
            )
        )
    )
    manager = installed(tmp_path, reader, catalog)
    manager.perform(PackageAction(op="reviewed-install", app="demo-app"))
    manager.registry.apply(
        ModuleCommand(op="enable", app="demo-app", permissions=("settings.write",))
    )
    signed(
        source,
        key,
        {
            **body,
            "issued_at": now - 5,
            "releases": [{**row, "version": "1.2.0", "sha256": sha(update), "url": new_url}],
        },
    )
    remote.next_attempt = 0
    assert remote.refresh(lambda: True)
    assert manager.stage_updates(now, lambda: True) == 0
    manager.set_auto("demo-app", True)
    assert manager.stage_updates(now, lambda: False) == 0
    assert manager.stage_updates(now, lambda: True) == 1
    record = manager.installed["demo-app"]
    assert record.current.manifest.version == "1.0.0" and record.pending is not None
    assert manager.registry.screen("demo-app")
    manager.apply_staged("demo-app")
    assert manager.installed["demo-app"].current.manifest.version == "1.2.0"
    with pytest.raises(ModuleUnavailable):
        manager.registry.screen("demo-app")
