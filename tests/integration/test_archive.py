import os
import sqlite3
import subprocess  # noqa: S404
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.archive import (
    Archive,
    ArchiveError,
    Artwork,
    CoverageError,
    Window,
    finished_windows,
)
from discovery_core.civitai_gateway import GatewayError, ListingGateway, Page, retry_after
from discovery_core.collection import Collection
from discovery_core.data_http import DataAction, DataServices
from discovery_core.legacy_archive import legacy_preview, migrate_legacy
from discovery_core.snapshots import (
    RecoverySnapshots,
    RestoreUnavailable,
    Snapshots,
    clear_abandoned_archive_staging,
)
from discovery_core.state import (
    CorePreferences,
    CoreSettingsUpdate,
    SettingsStore,
    installation_lock,
)
from legacy_source_fixture import seed_legacy_source

from scripts.verification_process import PROCESS_GROUP_FLAGS

DAY = date(2026, 11, 24)
WINDOW = Window.on(DAY, "morning")
CDN = "https://image.civitai.com/fixture/sample.webp"


def test_archive_staging_sweep_keeps_backups_and_unknown_local_files(tmp_path: Path) -> None:
    stage = tmp_path / ".legacy-import-testpath"
    stage.mkdir()
    (stage / "staging.sqlite").write_bytes(b"interrupted synthetic run")
    (stage / "staging.sqlite-journal").write_bytes(b"synthetic journal")
    unrelated = tmp_path / ".legacy-import-userwork"
    unrelated.mkdir()
    unknown = unrelated / "notes.txt"
    unknown.write_text("explicit fixture backup", encoding="utf-8")
    backups = tmp_path / "backups"
    backups.mkdir()
    active = backups / ("snapshot-" + "a" * 32 + ".sqlite")
    active.write_bytes(b"snapshot fixture")
    for suffix in (".tmp", ".tmp-journal"):
        (backups / ("snapshot-" + "a" * 32 + suffix)).write_bytes(b"abandoned staging")
    ordinary = backups / "unrelated.tmp"
    ordinary.write_bytes(b"keep this fixture")
    with installation_lock(tmp_path):
        clear_abandoned_archive_staging(tmp_path)
    assert not stage.exists()
    assert active.read_bytes() == b"snapshot fixture"
    assert ordinary.read_bytes() == b"keep this fixture"
    assert unknown.read_text(encoding="utf-8") == "explicit fixture backup"
    assert {path.name for path in backups.iterdir()} == {active.name, ordinary.name}


@pytest.mark.parametrize("operation", ("backup", "recovery", "import"))
def test_killed_archive_worker_recovers_staging_on_next_installation_lock(
    tmp_path: Path, operation: str
) -> None:
    root = tmp_path / "data"
    archive = Archive(root / "archive.sqlite")
    store = Snapshots(archive, root / "backups")
    saved = store.create()
    original = (store.root / saved).read_bytes()
    unrelated = store.root / "operator-copy.txt"
    unrelated.write_bytes(b"preserve this file")
    if operation == "recovery":
        archive.path.write_bytes(b"original damaged archive")
        archive.path.with_suffix(".sqlite-journal").write_bytes(b"original damaged journal")
    source = tmp_path / "fixture-v3.sqlite"
    original_source = b""
    if operation == "import":
        with closing(sqlite3.connect(source)) as legacy_db:
            seed_legacy_source(legacy_db)
        original_source = source.read_bytes()
    script = """
import os
import sys
import time
from pathlib import Path
from threading import Event

from discovery_core.archive import Archive
from discovery_core.legacy_archive import legacy_preview, migrate_legacy
from discovery_core.snapshots import RecoverySnapshots, Snapshots
from discovery_core.state import installation_lock

root = Path(sys.argv[1])
operation, saved = sys.argv[2:]
replace = os.replace

def wait_at(stage):
    ready = root / "fixture-ready.tmp"
    ready.write_text(stage.relative_to(root).as_posix(), encoding="utf-8")
    replace(ready, root / "fixture-ready")
    time.sleep(30)

def pause_before_publish(source, target):
    is_backup = target.parent == root / "backups" and target.suffix == ".sqlite"
    is_recovery = target == root / "archive.sqlite" and source.name == "restored.sqlite"
    if (operation == "backup" and is_backup) or (operation == "recovery" and is_recovery):
        wait_at(source)
    replace(source, target)

with installation_lock(root):
    os.replace = pause_before_publish
    if operation == "backup":
        Snapshots(Archive(root / "archive.sqlite"), root / "backups").create()
    elif operation == "recovery":
        RecoverySnapshots(root).restore(saved, saved, lambda: True)
    else:
        archive = Archive(root / "archive.sqlite")
        source = root.parent / "fixture-v3.sqlite"
        plan = legacy_preview(source, archive)
        migrate_legacy(source, archive, plan, Event(), lambda: True,
                      lambda _: wait_at(next(root.glob(".legacy-import-*/staging.sqlite"))))
"""
    # The Windows venv shim can spawn and wait for a second process. Kill the worker itself.
    executable = (
        str(Path(sys.base_prefix) / "python.exe") if sys.platform == "win32" else sys.executable
    )
    with subprocess.Popen(  # noqa: S603
        (executable, "-c", script, str(root), operation, saved),
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        creationflags=PROCESS_GROUP_FLAGS,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    ) as worker:
        try:
            ready = root / "fixture-ready"
            until = time.monotonic() + 8
            while not ready.is_file() and worker.poll() is None and time.monotonic() < until:
                time.sleep(0.025)
            assert ready.is_file(), "Snapshot subprocess did not reach the publish boundary."
            stage = root / ready.read_text(encoding="utf-8")
            assert stage.is_file()
            with pytest.raises(RuntimeError, match="already in use"), installation_lock(root):
                pytest.fail("A second installation opened during live snapshot staging.")
            assert stage.is_file()
            worker.kill()
            assert worker.wait(timeout=5) != 0
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=5)
    with installation_lock(root):
        clear_abandoned_archive_staging(root)
    assert not stage.exists()
    assert store.names() == [saved]
    assert (store.root / saved).read_bytes() == original
    assert unrelated.read_bytes() == b"preserve this file"
    if operation == "recovery":
        assert archive.path.read_bytes() == b"original damaged archive"
        journal_copies = list(root.glob("retained-archive-*/archive.sqlite-journal"))
        assert len(journal_copies) == 1
        assert journal_copies[0].read_bytes() == b"original damaged journal"
        assert not stage.parent.exists()
        with installation_lock(root):
            RecoverySnapshots(root).restore(saved, saved, lambda: True)
    elif operation == "import":
        assert not stage.parent.exists()
        assert archive.overview()["records"] == 0
        assert source.read_bytes() == original_source
        with installation_lock(root):
            plan = legacy_preview(source, archive)
            assert migrate_legacy(source, archive, plan, Event(), lambda: True).added == 1
        assert source.read_bytes() == original_source
    assert store.create() != saved


def test_emergency_restore_keeps_original_and_sidecars_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = tmp_path / "archive.sqlite"
    name = Snapshots(Archive(active), tmp_path / "backups").create()
    first = b"synthetic damaged archive"
    active.write_bytes(first)
    journal = tmp_path / "archive.sqlite-journal"
    journal.write_bytes(b"retained synthetic journal")
    replace = os.replace

    def fail_candidate(source: Path, target: Path) -> None:
        if source.name == "restored.sqlite" and target == active:
            raise OSError("private synthetic failure")
        replace(source, target)

    recovery = RecoverySnapshots(tmp_path)
    with pytest.raises(ArchiveError, match="authorization changed"):
        recovery.restore(name, name, lambda: False)
    with monkeypatch.context() as failed:
        failed.setattr(os, "replace", fail_candidate)
        with pytest.raises(RestoreUnavailable, match="Could not safely replace"):
            recovery.restore(name, name, lambda: True)
    assert active.read_bytes() == first
    assert journal.read_bytes() == b"retained synthetic journal"
    assert recovery.status()["archiveRecovery"] == "required"
    recovery.restore(name, name, lambda: True)
    assert not journal.exists()
    assert recovery.status()["archiveRecovery"] == "restored"
    assert all(
        path.read_bytes() == first for path in tmp_path.glob("retained-archive-*/archive.sqlite")
    )


def art(ident: int, offset: int, rating: int | None = 1, *, available: bool = True) -> Artwork:
    return Artwork(
        ident,
        WINDOW.start_ms + offset,
        "Synthetic Creator",
        media_type="image",
        rating=rating,
        thumbnail=CDN,
        availability="available" if available else "unavailable",
    )


def test_chicago_midnight_and_noon_use_literal_transition_instants() -> None:
    for chicago_day, opening, noon, end_of_day in (
        ("2024-11-03", "2024-11-03T05:00:00", "2024-11-03T18:00:00", "2024-11-04T06:00:00"),
        ("2025-03-09", "2025-03-09T06:00:00", "2025-03-09T17:00:00", "2025-03-10T05:00:00"),
    ):
        day = date.fromisoformat(chicago_day)
        morning, evening = Window.on(day, "morning"), Window.on(day, "evening")
        assert (morning.start_ms, morning.end_ms, evening.start_ms, evening.end_ms) == tuple(
            int(datetime.fromisoformat(stamp + "+00:00").timestamp() * 1000)
            for stamp in (opening, noon, noon, end_of_day)
        )


def test_chicago_days_keep_dst_and_never_collect_open_windows() -> None:
    spring = Window.on(date(2026, 3, 8), "morning")
    fall = Window.on(date(2026, 11, 1), "morning")
    assert spring.end_ms - spring.start_ms == 11 * 3600 * 1000
    assert fall.end_ms - fall.start_ms == 13 * 3600 * 1000
    assert finished_windows(datetime(2026, 11, 25, 0, tzinfo=UTC))[-1].segment == "morning"


def test_collection_coverage_does_not_depend_on_browsing_and_keeps_other_checkpoints(
    tmp_path: Path,
) -> None:
    settings = SettingsStore(tmp_path / "settings.json")
    requested: list[int] = []

    def fetch(rating: int, cursor: str | None, stop: Event) -> Page:
        assert not stop.is_set() and cursor is None
        requested.append(rating)
        return Page((art(100 + rating, -2, rating),), None, covered=True)

    service = DataServices(tmp_path, settings, lambda: None, fetch)
    service.collection.clock = lambda: datetime(2026, 11, 29, tzinfo=UTC)
    evening = Window.on(DAY, "evening")
    service.archive.queue([WINDOW, evening])
    service.archive.pause()
    settings.update_core(
        CoreSettingsUpdate(
            revision=0,
            values=CorePreferences(preview_ratings=("PG",), collection_coverage="mature"),
        )
    )
    service.perform(DataAction(action="refresh", day=DAY.isoformat()), manual_worker=True)
    assert requested == [1, 2, 4]
    with service.archive.connection() as db:
        other = db.execute("SELECT status FROM feeds WHERE rating IN (8,16)").fetchall()
    assert len(other) == 4 and all(row["status"] == "paused" for row in other)
    settings.update_core(
        CoreSettingsUpdate(
            revision=1,
            values=CorePreferences(preview_ratings=("XXX",), collection_coverage="safe"),
        )
    )
    service.collection.tick()
    assert requested == [1, 2, 4, 1, 2]
    held = service.archive.due(int(service.collection.clock().timestamp()))
    assert held is not None and held.rating == 4
    assert service.archive.overview()["days"] != service.overview()["days"]
    assert service.overview()["days"] == [
        {
            "day": DAY.isoformat(),
            "feeds": 4,
            "complete": 4,
            "paused": 0,
            "pages": 4,
            "dayComplete": True,
        }
    ]


def test_checkpoint_restart_and_conservative_completion(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue([WINDOW])
    feed = archive.due(0)
    assert feed and feed.rating == 1
    assert not archive.commit_page(
        feed,
        [art(1, 102), art(2, 101), art(2, 101)],
        "next",
        observed_at=10,
        ordered=True,
        covered=True,
    )
    reopened = Archive(archive.path)
    current = reopened.due(0)
    assert current and current.cursor == "next" and current.pages == 1
    with pytest.raises(CoverageError, match="repeated-cursor"):
        reopened.commit_page(
            current, [art(3, 100)], "next", observed_at=11, ordered=True, covered=True
        )
    assert reopened.overview()["records"] == 2
    assert reopened.commit_page(
        current,
        [art(3, 100), art(4, -1)],
        None,
        observed_at=11,
        ordered=True,
        covered=True,
    )
    assert reopened.overview()["records"] == 3
    next_feed = reopened.due(0)
    assert next_feed and next_feed.rating == 2
    assert not reopened.commit_page(
        next_feed,
        [],
        None,
        observed_at=12,
        ordered=True,
        covered=True,
    )
    overview = reopened.overview()
    assert overview["notices"] == ["coverage-unproven"]
    assert overview["days"] == [
        {
            "day": DAY.isoformat(),
            "feeds": 5,
            "complete": 1,
            "paused": 1,
            "pages": 3,
            "dayComplete": False,
        },
    ]


def test_filters_block_unknown_unavailable_and_foreign_media(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue([WINDOW])
    feed = archive.due(0)
    assert feed is not None
    unknown = art(10, 100, None)
    unsafe = Artwork(
        9,
        WINDOW.start_ms + 95,
        media_type="image",
        rating=1,
        thumbnail="https://other.invalid/secret",
        availability="available",
    )
    archive.commit_page(
        feed,
        [unknown, unsafe, art(8, 91, 1, available=False), art(7, 81, 16), art(6, 71), art(5, -1)],
        None,
        observed_at=0,
        ordered=True,
        covered=True,
    )
    assert archive.overview()["records"] == 5
    assert [row["id"] for row in archive.previews(["PG"])] == [6]
    assert [row["id"] for row in archive.previews(["XXX"])] == [7]
    assert archive.previews(["PG"], before=(WINDOW.start_ms + 71, 6)) == []


def test_manual_snapshot_restore_and_integrity(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    snapshots = Snapshots(archive, tmp_path / "backups")
    assert snapshots.names() == []
    assert not snapshots.root.exists()
    archive.queue([WINDOW])
    feed = archive.due(0)
    assert feed
    archive.commit_page(
        feed, [art(1, 15), art(2, -10)], None, observed_at=0, ordered=True, covered=True
    )
    saved = snapshots.create()
    assert snapshots.names() == [saved]
    newer = archive.due(0)
    assert newer
    archive.commit_page(
        newer, [art(3, 20), art(2, -10)], None, observed_at=1, ordered=True, covered=True
    )
    assert archive.overview()["records"] == 2
    assert archive.retention_preview(DAY + timedelta(days=1)) == 2
    with pytest.raises(ArchiveError):
        snapshots.restore(saved, "not-confirmed")
    snapshots.restore(saved, saved)
    assert archive.overview()["records"] == 1
    corrupted = snapshots.root / ("snapshot-" + "b" * 32 + ".sqlite")
    corrupted.write_text("not SQLite", encoding="utf-8")
    with pytest.raises(ArchiveError):
        snapshots.restore(corrupted.name, corrupted.name)
    assert archive.overview()["records"] == 1
    with pytest.raises(ArchiveError):
        snapshots.remove(saved, "not-confirmed")
    snapshots.remove(saved, saved)
    assert saved not in snapshots.names()
    assert archive.overview()["records"] == 1


def test_schedule_pause_restart_retry_and_batch_contention(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    now = datetime(2026, 11, 25, tzinfo=UTC)
    step = [now]
    fail = [True]
    calls: list[int] = []

    def fetch(rating: int, cursor: str | None, cancel: Event) -> Page:
        calls.append(rating)
        if fail[0]:
            raise GatewayError("provider-backoff", 300)
        return Page((), None)

    collection = Collection(archive, fetch, clock=lambda: step[0])
    assert collection.trigger(interval=12) > 0
    assert collection.trigger(interval=12) == 0
    assert collection.tick() == 0 and calls == [1]
    with archive.connection() as db:
        postponed = db.execute("SELECT due FROM feeds WHERE rating=1 AND attempts=1").fetchone()[0]
        assert postponed >= int(now.timestamp()) + 300
    assert collection.pause() > 0
    restarted = Collection(Archive(archive.path), fetch, clock=lambda: step[0])
    assert restarted.tick() == 0 and restarted.trigger(interval=12) == 0
    step[0] += timedelta(hours=12)
    assert restarted.trigger(interval=12) > 0
    fail[0] = False
    restarted.trigger(day=DAY, manual=True)
    assert restarted.tick() > 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        inserted = list(pool.map(lambda _: archive.queue([Window.on(DAY, "evening")]), range(8)))
    assert sum(inserted) <= 5
    with archive.connection() as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_gateway_fixed_url_account_cache_and_retry_after() -> None:
    assert (
        retry_after("Fri, 01 Jan 2027 00:00:10 GMT", datetime(2027, 1, 1, tzinfo=UTC).timestamp())
        == 10
    )
    calls: list[int] = []
    actor = [1]
    now = [1_000.0]

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red"
        assert request.url.path == "/api/v1/images"
        assert request.headers["Authorization"] == "Bearer fixture-grant"
        assert request.url.params["withMeta"] == "false"
        calls.append(actor[0])
        if request.url.params.get("cursor") == "pause":
            return httpx.Response(429, headers={"Retry-After": "37"})
        return httpx.Response(200, json={"items": [], "metadata": {}})

    gateway = ListingGateway(
        lambda: (actor[0], "fixture-grant"),
        engine=httpx.MockTransport(upstream),
        clock=lambda: now[0],
    )
    with ThreadPoolExecutor(max_workers=6) as pool:
        received = list(
            pool.map(lambda _: gateway.fetch(1, None, Event(), lane="interactive"), range(6))
        )
    assert len(received) == 6 and calls == [1]
    actor[0] = 2
    with pytest.raises(GatewayError, match="civitai-sign-in-required"):
        gateway.fetch(1, None, Event(), expected_owner=1)
    assert calls == [1]
    with pytest.raises(GatewayError, match="request-canceled"):
        gateway.fetch(1, None, Event(), expected_owner=2, allowed=lambda: False)
    assert calls == [1]
    gateway.fetch(1, None, Event(), lane="interactive")
    assert calls == [1, 2]
    with pytest.raises(GatewayError) as first:
        gateway.fetch(2, "pause", Event(), lane="interactive")
    assert first.value.retry_in == 37
    with pytest.raises(GatewayError, match="provider-backoff"):
        gateway.fetch(2, "after", Event(), lane="interactive")
    assert calls == [1, 2, 2]
    now[0] += 38
    gateway.fetch(2, "after", Event(), lane="interactive")
    assert calls == [1, 2, 2, 2]
