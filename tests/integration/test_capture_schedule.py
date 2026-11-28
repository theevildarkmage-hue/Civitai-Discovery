import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core import state
from discovery_core.archive import CHICAGO, Archive, Artwork, Window
from discovery_core.capture_schedule import capture_slots, stored_seed
from discovery_core.civitai_gateway import GatewayError, Page
from discovery_core.data_http import DataAction, DataServices
from discovery_core.diagnostics import Diagnostics
from discovery_core.state import CapturePreferences, CaptureUpdate, SettingsConflict, SettingsStore


def test_capture_defaults_preserve_distinction_between_fresh_and_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = SettingsStore(path)
    assert CapturePreferences.from_core(settings.read().core).model_dump() == {
        "enabled": True,
        "hours": 12,
        "coverage": "all",
        "minute": None,
    }
    path.write_text(
        '{"revision":7,"core":{"theme":"dark","preview_ratings":["PG","R"]}}',
        encoding="utf-8",
    )
    legacy = settings.read()
    assert legacy.revision == 7 and legacy.core.theme == "dark"
    assert CapturePreferences.from_core(legacy.core).model_dump() == {
        "enabled": False,
        "hours": 12,
        "coverage": "mature",
        "minute": None,
    }
    choices = CapturePreferences(enabled=True, hours=24, coverage="safe", minute=180)
    settings.update_capture(CaptureUpdate(revision=7, values=choices))
    reopened = SettingsStore(path).read()
    assert CapturePreferences.from_core(reopened.core) == choices
    assert reopened.core.preview_ratings == ("PG", "R") and reopened.core.theme == "dark"
    with pytest.raises(SettingsConflict):
        settings.update_capture(CaptureUpdate(revision=7, values=choices))


def test_chicago_slots_run_once_during_fall_repeat_and_shift_missing_minute() -> None:
    spring = datetime(2026, 3, 8, 8, 20, tzinfo=UTC)
    _, after = capture_slots(int(spring.timestamp()), 24, 150, 12)
    shifted = datetime.fromtimestamp(after, CHICAGO)
    assert (shifted.month, shifted.day, shifted.hour, shifted.minute) == (3, 8, 3, 30)
    fall = datetime(2026, 11, 1, 7, tzinfo=UTC)
    previous, following = capture_slots(int(fall.timestamp()), 24, 90, 12)
    assert datetime.fromtimestamp(previous, CHICAGO).fold == 0
    assert datetime.fromtimestamp(previous, UTC) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    assert datetime.fromtimestamp(following, CHICAGO).date() == fall.date() + timedelta(days=1)
    noon = datetime(2026, 11, 25, 12, tzinfo=CHICAGO)
    earlier, later = capture_slots(int(noon.timestamp()), 12, 930, 12)
    assert datetime.fromtimestamp(earlier, CHICAGO).hour == 3
    assert datetime.fromtimestamp(later, CHICAGO).hour == 15


def test_spread_seed_is_persisted_without_identity(tmp_path: Path) -> None:
    path = tmp_path / "capture.seed"
    seed = stored_seed(path)
    assert path.read_text(encoding="ascii").strip() == str(seed)
    assert stored_seed(path) == seed
    before, after = capture_slots(1_800_000_000, 12, None, seed)
    assert before <= 1_800_000_000 < after
    assert before % 43_200 == seed % 43_200 and after - before == 43_200


def test_failed_capture_writes_preserve_old_settings_and_cannot_stamp_a_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    settings = SettingsStore(path)
    original = CapturePreferences(enabled=False, hours=24, coverage="safe", minute=None)
    settings.update_capture(CaptureUpdate(revision=0, values=original))

    def denied(_path: Path, _payload: str) -> None:
        raise OSError("fixture write failure")

    with monkeypatch.context() as faulty:
        faulty.setattr(state, "atomic_write", denied)
        requested = CapturePreferences(enabled=True, hours=12, coverage="all", minute=180)
        with pytest.raises(OSError, match="fixture write failure"):
            settings.update_capture(CaptureUpdate(revision=1, values=requested))
    reopened = SettingsStore(path).read()
    assert reopened.revision == 1 and CapturePreferences.from_core(reopened.core) == original

    archive = Archive(tmp_path / "archive.sqlite")
    with archive.write() as db:
        db.execute(
            "CREATE TRIGGER capture_fixture_failure BEFORE INSERT ON scheduler "
            "BEGIN SELECT RAISE(ABORT,'fixture receipt failure'); END"
        )
    opening = Window.on(datetime(2026, 11, 25, tzinfo=CHICAGO).date(), "morning")
    with pytest.raises(sqlite3.IntegrityError, match="fixture receipt failure"):
        archive.queue((opening,), ratings=(1,), receipt=300)
    assert archive.last_trigger() is None and archive.due(300) is None
    with archive.write() as db:
        db.execute("DROP TRIGGER capture_fixture_failure")
    assert archive.queue((opening,), ratings=(1,), receipt=300) == 1
    assert archive.last_trigger() == 300 and archive.due(300) is not None


def test_capture_off_limits_manual_collection_even_if_automatic_jobs_are_queued(
    tmp_path: Path,
) -> None:
    clock = [datetime(2026, 11, 26, 12, tzinfo=CHICAGO)]
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate(
            revision=0,
            values=CapturePreferences(enabled=False, hours=12, coverage="safe", minute=90),
        )
    )
    requested = clock[0].date() - timedelta(days=1)
    earlier = Window.on(clock[0].date() - timedelta(days=5), "morning")
    calls: list[int] = []

    def fetch(level: int, cursor: str | None, stop: Event) -> Page:
        assert cursor is None and not stop.is_set()
        calls.append(level)
        if len(calls) == 1:
            raise GatewayError("fixture-throttle", retry_in=90)
        return Page((), None, covered=True)

    data = DataServices(
        tmp_path, settings, lambda: (1, "fixture-grant"), fetch, clock=lambda: clock[0]
    )
    data.archive.queue((earlier,), ratings=(1,))
    assert data.capture_step(int(clock[0].timestamp())) == 0 and not calls
    result = data.perform(
        DataAction(action="refresh", day=requested.isoformat()), manual_worker=False
    )
    assert result["queued"] == 4
    now = int(clock[0].timestamp())
    assert data.capture_step(now) == 0 and calls == [1]
    assert data.archive.last_trigger() is None
    assert data.capture_status()["retryAt"] == now + 90
    oldest = data.archive.due(now, ratings=(1,))
    assert oldest is not None and oldest.window == earlier and oldest.pages == 0

    clock[0] += timedelta(seconds=90)
    assert data.capture_step(int(clock[0].timestamp())) > 0
    assert set(calls) <= {1, 2}
    assert data.archive.last_trigger() is None
    remaining = data.archive.due(int(clock[0].timestamp()), ratings=(1,))
    assert remaining is not None and remaining.window == earlier


def test_scheduled_slot_is_queued_once_and_survives_an_offline_restart(tmp_path: Path) -> None:
    clock = [datetime(2026, 11, 26, 2, 59, tzinfo=CHICAGO)]
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate(
            revision=0,
            values=CapturePreferences(enabled=True, hours=24, coverage="safe", minute=180),
        )
    )
    auth = [False]
    calls: list[int] = []

    def credential() -> tuple[int, str] | None:
        return (1, "fixture-grant") if auth[0] else None

    def fetch(level: int, cursor: str | None, stop: Event) -> Page:
        calls.append(level)
        return Page(
            (
                Artwork(
                    10 + level,
                    int((clock[0] - timedelta(days=10)).timestamp() * 1000),
                    rating=level,
                ),
            ),
            None,
            covered=True,
        )

    first = DataServices(tmp_path, settings, credential, fetch, clock=lambda: clock[0])
    previous = datetime(2026, 11, 25, 3, tzinfo=CHICAGO)
    first.archive.mark_trigger(int(previous.timestamp()))
    assert first.capture_step(int(clock[0].timestamp())) == 0 and not calls
    clock[0] += timedelta(minutes=2)
    expected = int((clock[0] - timedelta(minutes=1)).timestamp())
    assert first.capture_step(int(clock[0].timestamp())) == 0 and not calls
    assert first.archive.last_trigger() == int(previous.timestamp())
    auth[0] = True
    assert first.capture_step(int(clock[0].timestamp())) > 0
    assert first.archive.last_trigger() == expected
    reopened = DataServices(tmp_path, settings, credential, fetch, clock=lambda: clock[0])
    assert reopened.capture_seed == first.capture_seed
    assert reopened.capture_status()["lastScheduledAt"] == expected
    assert reopened.capture_status()["nextRunAt"] == expected + 86_400


def test_malformed_listing_does_not_end_capture_or_complete_its_feed(tmp_path: Path) -> None:
    now = datetime(2026, 11, 26, 12, tzinfo=CHICAGO)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate(
            revision=0,
            values=CapturePreferences(enabled=False, hours=12, coverage="safe", minute=90),
        )
    )
    data = DataServices(tmp_path, settings, lambda: (1, "fixture-grant"), clock=lambda: now)
    data.diagnostics = Diagnostics(tmp_path)
    data.gateway.engine = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"[" * 10_000 + b"]" * 10_000)
    )
    # Retain the production listing parser but isolate this test from cursor discovery.
    data.collection.period_fetch = None
    reached_idle = Event()
    data.idle_tick = reached_idle.set
    data.perform(DataAction(action="refresh", day="2026-11-25"), manual_worker=False)
    with data.running():
        assert reached_idle.wait(3), "the capture worker did not reach its next cycle"
        status = data.capture_status()
        assert status["workerState"] == "running"
        assert status["pages"] == 0 and status["pending"] == 4
        assert isinstance(status["retryAt"], int)
    assert data.capture_status()["workerState"] == "stopped"


def test_capture_worker_reports_fault_then_recovers_and_stops(tmp_path: Path) -> None:
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    data.diagnostics = Diagnostics(tmp_path)
    recovered = Event()
    calls = 0

    def idle() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("private fixture detail must not be retained")
        recovered.set()

    data.idle_tick = idle
    with data.running():
        assert recovered.wait(4)
        assert data.capture_status()["workerState"] == "running"
        assert [event["code"] for event in data.diagnostics.export()] == [
            "module_idle_worker_fault"
        ]
        assert "private fixture detail" not in data.diagnostics.latest.read_text(encoding="utf-8")
    assert data.capture_status()["workerState"] == "stopped"
    assert data.capture_status()["nextRunAt"] is None
    with pytest.raises(ValueError, match="Restart Discovery"):
        data.perform(DataAction(action="refresh"), manual_worker=False)


@pytest.mark.parametrize("faulting", ["job", "catalog", "update"])
def test_background_lane_fault_does_not_slow_collection_or_skip_other_lanes(
    tmp_path: Path,
    faulting: str,
) -> None:
    now = datetime(2026, 11, 26, 12, tzinfo=CHICAGO)
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update_capture(
        CaptureUpdate(
            revision=0,
            values=CapturePreferences(enabled=False, hours=12, coverage="safe", minute=90),
        )
    )
    advanced = Event()
    calls = {"job": 0, "catalog": 0, "update": 0}
    count = 0

    def fetch(_rating: int, cursor: str | None, _cancel: Event) -> Page:
        nonlocal count
        count += 1
        if count > 9:
            advanced.set()
        return Page((), str(int(cursor or 0) + 1))

    def lane(name: str) -> None:
        calls[name] += 1
        if name == faulting:
            raise KeyError("synthetic detail")

    data = DataServices(tmp_path, settings, lambda: (1, "fixture-grant"), fetch, clock=lambda: now)
    data.diagnostics = Diagnostics(tmp_path)
    data.module_tick = lambda _: lane("job")
    data.catalog_tick = lambda: lane("catalog")
    data.package_tick = lambda _: lane("update")
    data.perform(DataAction(action="refresh", day="2026-11-25"), manual_worker=False)
    with data.running():
        assert advanced.wait(1.8), "An optional lane stalled unrelated collection work"
        assert data.capture_status()["workerState"] == "running"
    assert calls[faulting] == 1
    assert all(calls[name] > 1 for name in calls if name != faulting)
    assert data.diagnostics.export()[-1]["code"] == f"module_{faulting}_worker_fault"


def test_unexpected_diagnostic_failure_cannot_terminate_capture_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = DataServices(tmp_path, SettingsStore(tmp_path / "settings.json"), lambda: None)
    data.diagnostics = Diagnostics(tmp_path)
    advanced = Event()
    attempts = 0

    def capture(_now: int) -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("synthetic capture failure")
        advanced.set()
        return 0

    def diagnostic(_: str) -> None:
        raise RuntimeError("synthetic diagnostic failure")

    monkeypatch.setattr(data.diagnostics, "append", diagnostic)
    monkeypatch.setattr(data, "capture_step", capture)
    with data.running():
        assert advanced.wait(4)
        assert data.capture_status()["workerState"] == "running"
