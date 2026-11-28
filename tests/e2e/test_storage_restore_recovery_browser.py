import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from conftest import serve
from discovery_core.archive import UPSERT, Archive, Artwork, Window
from discovery_core.data_http import DataServices
from discovery_core.snapshots import RecoverySnapshots, Snapshots
from discovery_core.state import SettingsStore
from discovery_core.vault import Vault
from gallery_fixture import DAY
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (768, 1024)])
def test_damaged_primary_archive_can_restore_only_confirmed_verified_backup(
    tmp_path: Path, width: int, height: int
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    moment = Window.on(DAY, "morning").start_ms + 1
    with archive.write() as db:
        db.execute(UPSERT, Artwork(25, moment, "Synthetic Restore", rating=1).columns("fixture", 1))
    backups = tmp_path / "backups"
    vault = Vault(tmp_path / "identity.vault", b"A" * 32)
    snapshots = Snapshots(archive, backups)
    snapshots.proof = vault.archive_proof
    name = snapshots.create(612)
    foreign = snapshots.create(613)
    bad = "snapshot-" + "a" * 32 + ".sqlite"
    bad_bytes = b"synthetic invalid backup"
    (backups / bad).write_bytes(bad_bytes)
    (backups / bad).with_suffix(".owner-proof").write_bytes(
        (vault.archive_proof(612, bad, hashlib.sha256(bad_bytes).hexdigest()) + "\n").encode(
            "ascii"
        ),
    )
    damaged = b"synthetic damaged primary archive"
    archive.path.write_bytes(damaged)
    recovery = RecoverySnapshots(tmp_path)
    recovery.proof = vault.archive_proof
    with (
        contextmanager(serve)(
            tmp_path, fixtures=True, fixture_owner=612, archive_recovery=recovery
        ) as app,
        httpx.Client(base_url=app.url, timeout=5, trust_env=False) as guest,
        sync_playwright() as play,
    ):
        command = {"action": "restore", "name": name, "confirmation": name}
        assert guest.put("/api/data", headers={"Origin": app.url}, json=command).status_code == 401
        foreign_command = {"action": "restore", "name": foreign, "confirmation": foreign}
        assert (
            guest.put(
                "/api/data", headers={**app.headers, "Origin": app.url}, json=foreign_command
            ).status_code
            == 409
        )
        assert archive.path.read_bytes() == damaged
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            extra_http_headers=app.headers,
        )
        page.goto(app.url)
        expect(
            page.get_by_text("The local archive could not be opened.", exact=False)
        ).to_be_visible()
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        picker = page.get_by_label("Saved backup")
        expect(
            page.get_by_text("Archive unavailable. Select a saved backup", exact=False)
        ).to_be_visible()
        expect(page.get_by_role("button", name="Create backup")).to_be_hidden()
        expect(page.get_by_role("heading", name="Retention preview")).to_be_hidden()
        expect(page.get_by_role("heading", name="Collection coverage")).to_be_hidden()
        confirm = page.get_by_role("checkbox", name="Replace the current archive", exact=False)
        restore = page.get_by_role("button", name="Restore backup", exact=False)
        picker.select_option(bad)
        confirm.check()
        restore.click()
        expect(
            page.get_by_text("The damaged archive could not be safely replaced.")
        ).to_be_visible()
        assert archive.path.read_bytes() == damaged
        picker.select_option(name)
        confirm.check()
        restore.click()
        expect(
            page.get_by_text("Verified backup restored. Restart Discovery", exact=False)
        ).to_be_visible()
        expect(restore).to_be_disabled()
        shots = Path("artifacts/foundation/archive-recovery")
        shots.mkdir(parents=True, exist_ok=True)
        expect(picker).to_be_disabled()
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=shots / f"restored-{width}.png")
        browser.close()
    retained = list(tmp_path.glob("retained-archive-*/archive.sqlite"))
    assert len(retained) == 1 and retained[0].read_bytes() == damaged
    with Archive(archive.path).connection() as db:
        assert [tuple(row) for row in db.execute("SELECT id,creator FROM metadata")] == [
            (25, "Synthetic Restore")
        ]


def test_storage_backup_exports_only_the_confirmed_local_archive(tmp_path: Path) -> None:
    root = tmp_path / "local"
    data = DataServices(root, SettingsStore(root / "settings.json"), lambda: None)
    window = Window.on(DAY, "morning")
    with data.archive.write() as db:
        db.execute(
            UPSERT,
            Artwork(1, window.start_ms + 1, "Synthetic Artist", rating=1).columns("synthetic", 1),
        )
    private = {
        root / "identity.vault": b"synthetic-private-vault-canary",
        root / "social-signals.json": b"synthetic-private-personal-canary",
        root / "creator-history.sqlite": b"synthetic-private-history-canary",
    }
    for path, value in private.items():
        path.write_bytes(value)
    with (
        contextmanager(serve)(root, fixtures=True, data=data) as app,
        httpx.Client(base_url=app.url, timeout=5.0, trust_env=False) as other_browser,
        sync_playwright() as play,
    ):
        assert (
            other_browser.put(
                "/api/data", headers={"Origin": app.url}, json={"action": "backup"}
            ).status_code
            == 401
        )
        assert not data.snapshots.names()
        browser = play.chromium.launch()
        page = browser.new_page(extra_http_headers=app.headers, service_workers="block")
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        expect(page.get_by_text("1 metadata records", exact=False)).to_be_visible()
        page.get_by_role("button", name="Create backup").click()
        expect(page.get_by_text("Local backup saved.")).to_be_visible()
        expect(page.get_by_label("Saved backup").locator("option")).to_have_count(2)
        names = data.snapshots.names()
        assert len(names) == 1
        snapshot = data.snapshots.root / names[0]
        assert list(data.snapshots.root.iterdir()) == [snapshot]
        backup_bytes = snapshot.read_bytes()
        assert all(
            value not in backup_bytes and path.read_bytes() == value
            for path, value in private.items()
        )
        with closing(
            sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as saved:
            assert saved.execute("SELECT id, creator FROM metadata").fetchall() == [
                (1, "Synthetic Artist")
            ]
            assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        browser.close()


@pytest.mark.parametrize(("width", "height", "theme"), [(1440, 900, "dark"), (768, 1024, "light")])
def test_interrupted_sqlite_restore_rolls_back_then_can_be_retried(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    height: int,
    theme: Literal["dark", "light"],
) -> None:
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    window = Window.on(DAY, "morning")
    # Enough real metadata pages to enter the native SQLite backup before commit.
    # The range and URL are synthetic and the media is never requested in Storage.
    rows = [
        Artwork(
            ident,
            window.start_ms + ident,
            "Synthetic Creator",
            rating=1,
            thumbnail=f"https://image.civitai.com/fixture/{ident}/" + "f" * 800 + ".png",
        ).columns("synthetic", 1)
        for ident in range(1, 1801)
    ]
    with data.archive.write() as db:
        db.executemany(UPSERT, rows)
        assert db.execute("PRAGMA page_count").fetchone()[0] > 256
    snapshot = data.snapshots.create()
    original_snapshot = (data.snapshots.root / snapshot).read_bytes()
    with data.archive.write() as db:
        db.execute("DELETE FROM metadata WHERE id > 9")
        db.execute("UPDATE metadata SET creator='Live archive before restore' WHERE id=1")

    fault = True
    steps: list[tuple[int, int]] = []

    class InterruptDuringBackup(sqlite3.Connection):
        def backup(  # noqa: PLR0913
            self,
            target: sqlite3.Connection,
            *,
            pages: int = -1,
            progress: Callable[[int, int, int], object] | None = None,
            name: str = "main",
            sleep: float = 0.25,
        ) -> None:
            assert pages == 256 and progress is None

            def stop_after_first_step(status: int, remaining: int, total: int) -> None:
                if fault:
                    assert status == sqlite3.SQLITE_OK and 0 < remaining < total
                    steps.append((remaining, total))
                    raise sqlite3.OperationalError("Private fixture failure must not be displayed")

            super().backup(
                target, pages=pages, progress=stop_after_first_step, name=name, sleep=sleep
            )

    open_sqlite = sqlite3.connect
    source_uri = (data.snapshots.root / snapshot).resolve().as_uri() + "?mode=ro&immutable=1"

    def connect(path: str | Path, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        if path == source_uri:
            kwargs["factory"] = InterruptDuringBackup
        connection = open_sqlite(path, *args, **kwargs)
        assert isinstance(connection, sqlite3.Connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    shots = Path("artifacts/foundation/settings-startup/captures")
    shots.mkdir(parents=True, exist_ok=True)
    with (
        contextmanager(serve)(tmp_path, fixtures=True, data=data) as app,
        sync_playwright() as play,
    ):
        browser = play.chromium.launch()
        page = browser.new_page(
            viewport={"width": width, "height": height},
            color_scheme=theme,
            extra_http_headers=app.headers,
            service_workers="block",
        )
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(error.message))
        page.goto(app.url)
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name="Storage", exact=True).click()
        expect(page.get_by_text("9 metadata records", exact=False)).to_be_visible()
        page.get_by_label("Saved backup").select_option(snapshot)
        confirm = page.get_by_role("checkbox", name="Replace the current archive", exact=False)
        restore = page.get_by_role("button", name="Restore backup")
        confirm.check()
        with page.expect_response(
            lambda res: res.url.endswith("/api/data") and res.request.method == "PUT"
        ) as attempt:
            restore.click()
        assert attempt.value.status == 503
        assert "Private fixture failure" not in attempt.value.text()
        assert len(steps) == 1
        expect(
            page.get_by_text("Could not finish restoring this backup.", exact=False)
        ).to_be_visible()
        expect(page.get_by_text("Archive restored.", exact=True)).to_have_count(0)
        expect(page.get_by_text("9 metadata records", exact=False)).to_be_visible()
        with data.archive.connection() as db:
            assert (
                db.execute("SELECT creator FROM metadata WHERE id=1").fetchone()[0]
                == "Live archive before restore"
            )
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (data.snapshots.root / snapshot).read_bytes() == original_snapshot
        page.screenshot(path=shots / f"restore-interrupted-{width}.png", full_page=True)
        fault = False
        expect(restore).to_be_enabled()
        expect(confirm).to_be_checked()
        restore.click()
        expect(page.get_by_text("Archive restored.", exact=True)).to_be_visible()
        expect(page.get_by_text("1,800 metadata records", exact=False)).to_be_visible()
        page.screenshot(path=shots / f"restore-retried-{width}.png", full_page=True)
        assert not errors
        browser.close()
