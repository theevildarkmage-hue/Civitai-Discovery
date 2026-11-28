from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from conftest import Harness, serve
from discovery_core.diagnostics import Diagnostics
from discovery_core.network import NetworkPolicy
from discovery_core.state import (
    CoreSettingsUpdate,
    Recovery,
    SettingsConflict,
    SettingsStore,
    installation_lock,
)
from pydantic import BaseModel, ConfigDict, ValidationError


def test_private_routes_require_login(app_url: str) -> None:
    with httpx.Client(base_url=app_url, trust_env=False) as client:
        assert client.get("/api/bootstrap").json() == {
            "authenticated": False,
            "identityConfigured": False,
            "cloud": "signed-out",
            "blocked": "",
        }
        for route in ("settings", "apps", "diagnostics"):
            assert client.get(f"/api/{route}").status_code == 401
        assert client.put("/api/settings", json={}, headers={"Origin": app_url}).status_code == 401


def test_isolated_settings_and_stale_revision(local_app: Harness) -> None:
    with httpx.Client(base_url=local_app.url, trust_env=False, headers=local_app.headers) as client:
        first = client.get("/api/settings").json()
        assert first == {
            "revision": 0,
            "values": {
                "theme": "system",
                "preview_ratings": ["PG", "PG-13"],
                "port": 8907,
                "collection_hours": 12,
                "collection_coverage": "all",
                "collection_auto": True,
                "collection_minute": None,
                "detail_video_sound": True,
                "check_for_updates": True,
                "hide_high_volume_creators": True,
                "high_volume_threshold": 50,
                "apply_account_filters": True,
                "apply_artwork_filters": True,
                "apply_tag_filters": True,
            },
            "listenerMode": "loopback",
        }
        body = {
            "revision": 0,
            "values": {"theme": "light", "preview_ratings": ["PG"], "port": 8991},
        }
        assert client.put("/api/settings", json=body).status_code == 403
        with_origin = {"Origin": local_app.url}
        assert (
            client.put(
                "/api/settings", json=body, headers={"Origin": "https://other.invalid"}
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/settings", json={"extra": "opaque input"}, headers=with_origin
            ).status_code
            == 422
        )
        for invalid in (
            {"collection_coverage": "unlimited"},
            {"detail_video_sound": "false"},
            {"check_for_updates": "false"},
            {"high_volume_threshold": 55},
            {"hide_high_volume_creators": 0},
        ):
            assert (
                client.put(
                    "/api/settings", json={"revision": 0, "values": invalid}, headers=with_origin
                ).status_code
                == 422
            )
        assert (
            client.put(
                "/api/settings",
                content="x" * 8000,
                headers={**with_origin, "Content-Type": "application/json"},
            ).status_code
            == 413
        )
        assert client.get("/api/settings").json() == first
        response = client.put("/api/settings", json=body, headers=with_origin)
        assert response.status_code == 200
        assert response.json()["revision"] == 1
        assert client.put("/api/settings", json=body, headers=with_origin).status_code == 409
        reopened = SettingsStore(local_app.services.settings.path).read()
        assert reopened.core.port == 8991
        assert reopened.core.preview_ratings == ("PG",)
        assert reopened.modules == {}


class ExampleModuleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int


def test_partial_settings_client_cannot_reenable_automatic_updates(tmp_path: Path) -> None:
    target = SettingsStore(tmp_path / "settings.json")
    target.update_core(
        CoreSettingsUpdate.model_validate({"revision": 0, "values": {"check_for_updates": False}})
    )
    saved = target.update_core(
        CoreSettingsUpdate.model_validate({"revision": 1, "values": {"theme": "light"}})
    )
    assert saved.core.theme == "light" and saved.core.check_for_updates is False
    assert SettingsStore(target.path).read().core.check_for_updates is False


def test_module_validation_retains_other_namespaces(tmp_path: Path) -> None:
    settings = SettingsStore(
        tmp_path / "settings.json",
        {"example": ExampleModuleSettings, "other": ExampleModuleSettings},
    )
    settings.update_module("example", 0, {"limit": 2})
    settings.update_module("other", 1, {"limit": 1})
    with pytest.raises(ValidationError):
        settings.update_module("example", 2, {"port": 2000})
    with pytest.raises(ValueError, match="Unknown module"):
        settings.update_module("core", 2, {"limit": 123})
    with pytest.raises(SettingsConflict):
        settings.update_module("other", 1, {"limit": 43})
    assert settings.read().modules == {"example": {"limit": 2}, "other": {"limit": 1}}
    assert settings.read().core.port == 8907


def test_recovery_remembers_interrupted_boots(tmp_path: Path) -> None:
    receipt = tmp_path / "boot-state.json"
    assert not Recovery(receipt).begin().safe_mode
    assert Recovery(receipt).begin().interrupted == 1
    assert Recovery(receipt).begin().interrupted == 2
    assert Recovery(receipt).begin().safe_mode
    assert Recovery(receipt).finish().safe_mode
    assert Recovery(receipt).begin().safe_mode
    Recovery(receipt).set_safe_mode(False)
    assert not Recovery(receipt).finish().safe_mode
    assert not Recovery(receipt).begin().safe_mode


def test_damaged_boot_receipt_stays_untouched_in_safe_mode(tmp_path: Path) -> None:
    started = contextmanager(serve)
    path = tmp_path / "boot-state.json"
    damaged = b'{"invalid":"private synthetic detail"'
    path.write_bytes(damaged)
    with started(tmp_path, fixtures=True) as app:
        with httpx.Client(base_url=app.url, trust_env=False, headers=app.headers) as client:
            report = client.get("/api/diagnostics")
            assert report.status_code == 200
            assert report.json()["safeMode"] is True
            assert report.json()["bootReceiptDamaged"] is True
            assert "private synthetic detail" not in report.text
            override = client.put("/api/recovery", json=False, headers={"Origin": app.url})
            assert override.status_code == 409
            assert "private synthetic detail" not in override.text
            assert path.read_bytes() == damaged
    assert path.read_bytes() == damaged


def test_installation_lock_is_exclusive(tmp_path: Path) -> None:
    with installation_lock(tmp_path):
        with pytest.raises(RuntimeError, match="already in use"):
            with installation_lock(tmp_path):
                pytest.fail("Concurrent instance acquired the profile")
    with installation_lock(tmp_path):
        assert (tmp_path / "server.lock").is_file()


def test_diagnostics_rotation_and_redaction(tmp_path: Path) -> None:
    logs = Diagnostics(tmp_path, max_bytes=180)
    for _ in range(12):
        logs.append("startup")
    assert logs.previous.is_file()
    assert logs.latest.stat().st_size <= 180
    assert logs.previous.stat().st_size <= 180
    with logs.latest.open("ab") as file:
        file.write(b'{"at":"secret-string","code":"startup","raw":"must not escape"}')
    assert logs.export()
    assert all(row.keys() == {"at", "code"} and row["code"] == "startup" for row in logs.export())


def test_network_modes_reject_unsafe_configuration() -> None:
    for text in (
        "http://discovery.test",
        "https://discovery.test/app",
        "https://user@example.com",
    ):
        with pytest.raises(ValueError):
            NetworkPolicy.remote(text, tls=False, port=8907)
    with pytest.raises(ValueError):
        NetworkPolicy.remote("https://discovery.test", tls=True, port=8907)
    remote = NetworkPolicy.remote("https://discovery.test:8907", tls=True, port=8907)
    assert remote.bind_host == "0.0.0.0"  # noqa: S104 - assert opt-in TLS contract
    assert remote.hosts == {"discovery.test:8907"}
    proxy = NetworkPolicy.remote("https://discovery.test", tls=False, port=8907)
    assert proxy.bind_host == "127.0.0.1"
    assert proxy.origins == {"https://discovery.test"}


def test_settings_and_safe_mode_survive_server_restart(tmp_path: Path) -> None:
    started = contextmanager(serve)
    with started(tmp_path, fixtures=True) as app:
        with httpx.Client(base_url=app.url, headers=app.headers, trust_env=False) as client:
            body = {
                "revision": 0,
                "values": {
                    "theme": "dark",
                    "port": 8919,
                    "preview_ratings": ["PG"],
                    "apply_tag_filters": False,
                    "collection_coverage": "mature",
                    "collection_auto": False,
                    "collection_minute": 905,
                    "detail_video_sound": False,
                    "check_for_updates": False,
                    "hide_high_volume_creators": False,
                    "high_volume_threshold": 150,
                },
            }
            assert client.put("/api/settings", json=body, headers={"Origin": app.url}).is_success
            assert client.put("/api/recovery", json=True, headers={"Origin": app.url}).is_success
            assert client.get("/api/apps").json() == {"optional": [], "safeMode": True}
    with started(tmp_path, fixtures=True) as app:
        with httpx.Client(base_url=app.url, headers=app.headers, trust_env=False) as client:
            state = client.get("/api/settings").json()
            assert state["revision"] == 1
            assert state["values"] == {
                "theme": "dark",
                "port": 8919,
                "preview_ratings": ["PG"],
                "collection_hours": 12,
                "collection_coverage": "mature",
                "collection_auto": False,
                "collection_minute": 905,
                "detail_video_sound": False,
                "check_for_updates": False,
                "hide_high_volume_creators": False,
                "high_volume_threshold": 150,
                "apply_account_filters": True,
                "apply_artwork_filters": True,
                "apply_tag_filters": False,
            }
            assert client.get("/api/apps").json() == {"optional": [], "safeMode": True}
