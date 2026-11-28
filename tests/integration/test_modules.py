import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from discovery_core.app_packages import PackageManager
from discovery_core.content_mirror import ContentMirror
from discovery_core.content_policy import Audience
from discovery_core.identity import SessionState
from discovery_core.module_contracts import ModuleCommand, ModulePackage
from discovery_core.modules import ModuleRegistry, ModuleUnavailable
from discovery_core.social_gateway import SocialGateway
from discovery_core.state import Recovery, SettingsStore
from pydantic import ValidationError


def pack(root: Path, value: dict[str, object], other: Path | None = None) -> None:
    name = value["id"]
    assert isinstance(name, str)
    target = root / "modules" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "app.json").write_text(json.dumps(value), encoding="utf-8")
    if other:
        (target / other.name).write_text("", encoding="utf-8")


def example() -> dict[str, object]:
    return json.loads(Path("modules/field-notes/app.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def companion() -> dict[str, object]:
    return json.loads(Path("templates/module/app.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def command(values: dict[str, object]) -> ModuleCommand:
    return ModuleCommand.model_validate_json(json.dumps(values))


def test_public_schema_matches_runtime() -> None:
    path = Path("packages/contracts/module-v1.schema.json")
    assert json.loads(path.read_text(encoding="utf-8")) == ModulePackage.model_json_schema()


def test_verify_rating_applies_to_generic_archive_without_imported_rules(tmp_path: Path) -> None:
    pack(tmp_path, example())
    content = ContentMirror(tmp_path, SocialGateway(lambda: None))
    archive = [{"id": 11, "creator": "Synthetic", "media_type": "image", "thumbnail": "sample"}]

    def filtered(_limit: int, audience: Audience) -> list[dict[str, object]]:
        return [row for row in archive if audience.allows(11, 5, "Synthetic")]

    registry = ModuleRegistry(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        Recovery(tmp_path / "boot.json"),
        lambda _limit: archive,
        content=content,
        filtered_previews=filtered,
    )
    app = registry.packages["field-notes"]
    registry.apply(command({"app": app.id, "op": "enable", "permissions": app.permissions}))
    first = SessionState(True, "online", owner_id=7)
    assert registry.media_source(app.id, 11, viewer=first) == ("sample", "image")
    content.accept_rating(7, 11, 16)
    assert "Synthetic" not in json.dumps(registry.screen(app.id, first))
    with pytest.raises(ModuleUnavailable):
        registry.media_source(app.id, 11, viewer=first)
    assert registry.media_source(app.id, 11, viewer=SessionState(True, "online", owner_id=8)) == (
        "sample",
        "image",
    )


def test_community_reaction_state_cannot_claim_ambient_social_authority() -> None:
    spec = ModulePackage.model_validate_json(Path("modules/community/app.json").read_bytes())
    assert "artwork.reactions.read" in spec.permissions
    assert "artwork.reactions.write" in spec.permissions
    assert "gallery.actions" not in spec.permissions
    document = spec.model_dump(mode="json")
    document["permissions"].remove("artwork.reactions.read")
    document["permissions"].append("gallery.actions")
    with pytest.raises(ValidationError, match="Reaction state requires explicit read permission"):
        ModulePackage.model_validate_json(json.dumps(document))
    document = spec.model_dump(mode="json")
    document["permissions"].remove("artwork.reactions.write")
    document["permissions"].append("gallery.actions")
    with pytest.raises(ValidationError, match="Reaction controls require explicit read and write"):
        ModulePackage.model_validate_json(json.dumps(document))
    document = spec.model_dump(mode="json")
    document["permissions"].remove("artwork.follow.write")
    document["permissions"].append("gallery.actions")
    with pytest.raises(ValidationError, match="Follow controls require explicit read and write"):
        ModulePackage.model_validate_json(json.dumps(document))


def test_apps_scope_activation_events_and_settings(tmp_path: Path) -> None:
    pack(tmp_path, example())
    pack(tmp_path, companion())
    settings = SettingsStore(tmp_path / "settings.json")
    recovery = Recovery(tmp_path / "boot-state.json")
    registry = ModuleRegistry(
        tmp_path,
        settings,
        recovery,
        lambda _: [
            {"id": 11, "creator": "Synthetic", "media_type": "image", "thumbnail": "never-expose"}
        ],
    )
    assert len(registry.packages) == 2
    with pytest.raises(ModuleUnavailable):
        registry.screen("field-notes")
    with pytest.raises(ModuleUnavailable):
        registry.apply(command({"app": "field-notes", "op": "enable"}))
    app = registry.packages["field-notes"]
    registry.apply(command({"app": app.id, "op": "enable", "permissions": app.permissions}))
    assert "never-expose" not in json.dumps(registry.screen(app.id))
    assert "Synthetic" in json.dumps(registry.screen(app.id))
    registry.apply(command({"app": app.id, "op": "settings", "compact": True}))
    assert settings.read().modules == {app.id: {"compact": True}}
    other = registry.packages["studio-companion"]
    registry.apply(command({"app": other.id, "op": "enable", "permissions": other.permissions}))
    assert "studio-companion" in json.dumps(registry.screen(app.id))
    with pytest.raises(ModuleUnavailable):
        registry.apply(command({"app": other.id, "op": "settings", "compact": True}))
    registry.apply(command({"app": app.id, "op": "publish", "topic": "studio.signal"}))
    assert registry.screen(other.id)["recentEvent"] == "studio.signal"
    with pytest.raises(ModuleUnavailable):
        registry.apply(command({"app": app.id, "op": "publish", "topic": "studio.signal"}))
    registry.apply(command({"app": other.id, "op": "disable"}))
    assert "studio-companion" not in json.dumps(registry.screen(app.id))
    recovery.set_safe_mode(True)
    with pytest.raises(ModuleUnavailable):
        registry.screen(app.id)
    recovery.set_safe_mode(False)
    assert registry.screen(app.id)["compact"]
    pack(tmp_path, {**example(), "summary": "Changed contents need new approval."})
    reopened = ModuleRegistry(tmp_path, settings, recovery, lambda _: [])
    with pytest.raises(ModuleUnavailable):
        reopened.screen(app.id)
    assert settings.read().modules == {app.id: {"compact": True}}


def test_module_package_rejects_executable_shape_and_unknown_permissions(tmp_path: Path) -> None:
    payload = example()
    for altered in (
        {**payload, "entry": "app.mjs"},
        {**payload, "permissions": ["raw.sql"]},
        {**payload, "permissions": ["host.shell"]},
        {**payload, "screen": [{"kind": "http", "title": "Test fetch"}]},
        {**payload, "screen": [{"kind": "archive", "title": "Huge", "maximum": 5000}]},
    ):
        with pytest.raises(ValidationError):
            ModulePackage.model_validate_json(json.dumps(altered))
    pack(tmp_path, payload, other=Path("app.mjs"))
    registry = ModuleRegistry(
        tmp_path, SettingsStore(tmp_path / "settings"), Recovery(tmp_path / "boot"), lambda _: []
    )
    assert registry.status()["optional"] == []
    assert registry.status()["rejected"] == 1


def test_oversized_manifests_and_media_grants_are_denied(tmp_path: Path) -> None:
    pack(tmp_path, example())
    target = tmp_path / "modules" / "field-notes" / "app.json"
    target.write_bytes(target.read_bytes() + b" " * 49_152)
    registry = ModuleRegistry(
        tmp_path,
        SettingsStore(tmp_path / "settings"),
        Recovery(tmp_path / "boot"),
        lambda _: [],
    )
    assert registry.status()["rejected"] == 1
    altered = {**example(), "permissions": ["archive.read", "events.publish", "jobs.summary"]}
    with pytest.raises(ValidationError, match="Media-enabled"):
        ModulePackage.model_validate_json(json.dumps(altered))


def test_replaced_package_cannot_run_obsolete_job_after_authorization(tmp_path: Path) -> None:
    observations: list[int] = []

    def preview(limit: int) -> list[dict[str, object]]:
        observations.append(limit)
        return []

    registry = ModuleRegistry(
        tmp_path,
        SettingsStore(tmp_path / "settings.json"),
        Recovery(tmp_path / "boot-state.json"),
        preview,
    )
    manager = PackageManager(tmp_path, registry)
    name = "replaceable-notes"

    def install(version: str, *, job: bool) -> None:
        spec = {**example(), "id": name, "version": version}
        if not job:
            spec.pop("job")
        with io.BytesIO() as output:
            with zipfile.ZipFile(output, "w") as zipped:
                zipped.writestr("app.json", json.dumps(spec))
            package = output.getvalue()
        manager.install(package, hashlib.sha256(package).hexdigest(), "upload")
        registry.apply(
            command(
                {"app": name, "op": "enable", "permissions": registry.packages[name].permissions}
            )
        )

    install("1.0.0", job=True)

    def authorize_and_replace() -> int:
        install("2.0.0", job=False)
        return 34

    assert registry.run_jobs(1000, authorize_and_replace, lambda: 34) == 0
    assert observations == []
    assert name not in registry.jobs.read()
    install("3.0.0", job=True)
    assert registry.run_jobs(1001, lambda: 34, lambda: 34) == 1
    assert observations == [12]
    assert registry.jobs.read()[name].at == 1001
    assert registry.run_jobs(50_000, lambda: 34, lambda: None) == 0
    assert observations == [12]
    owners = iter([34, None])
    assert registry.run_jobs(50_000, lambda: 34, lambda: next(owners)) == 0
    assert observations == [12, 12]
    assert registry.jobs.read()[name].at == 1001


def test_jobs_run_with_bound_admission_and_persistent_receipts(tmp_path: Path) -> None:
    names = ("one-job", "two-job", "three-job")
    for name in names:
        pack(tmp_path, {**example(), "id": name})
    settings = SettingsStore(tmp_path / "settings.json")
    recovery = Recovery(tmp_path / "boot-state.json")
    registry = ModuleRegistry(tmp_path, settings, recovery, lambda _: [])
    for name in names:
        registry.apply(
            command(
                {"app": name, "op": "enable", "permissions": registry.packages[name].permissions}
            )
        )
    assert registry.run_jobs(1000, lambda: None, lambda: 34) == 0
    assert registry.run_jobs(1000, lambda: 34, lambda: 34) == 2
    reopened = ModuleRegistry(tmp_path, settings, recovery, lambda _: [])
    assert reopened.run_jobs(1001, lambda: 34, lambda: 34) == 1
    assert reopened.run_jobs(1002, lambda: 34, lambda: 34) == 0
    reopened.apply(command({"app": names[0], "op": "disable"}))
    recovery.set_safe_mode(True)
    assert reopened.run_jobs(50_000, lambda: 34, lambda: 34) == 0
    recovery.set_safe_mode(False)
    assert reopened.run_jobs(50_000, lambda: 34, lambda: 34) == 2
    assert reopened.jobs.read()[names[0]].at == 1000
