from datetime import UTC, date, datetime
from email.utils import format_datetime
from pathlib import Path
from threading import Event

import httpx
import pytest
from dated_collection_fixture import item, result, seed_archive_peers
from discovery_core.archive import Archive, Artwork, Window
from discovery_core.civitai_gateway import ENDPOINT, GatewayError, ListingGateway

DAY = date(2024, 11, 3)
MORNING = Window.on(DAY, "morning")


def test_dated_compatibility_cursor_is_exact_and_restart_uses_returned_cursor(
    tmp_path: Path,
) -> None:
    calls: list[str] = []
    owner = [613]
    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue((MORNING,), ratings=(1,))

    def provider(request: httpx.Request) -> httpx.Response:
        assert str(request.url.copy_with(query=None)) == ENDPOINT
        assert (
            "cookie" not in request.headers and request.headers["authorization"] == "Bearer fixture"
        )
        assert (
            request.url.params["browsingLevel"] == "1" and request.url.params["withMeta"] == "false"
        )
        cursor = request.url.params["cursor"]
        calls.append(cursor)
        if cursor.startswith("feed:"):
            return httpx.Response(400)
        if cursor.startswith("0|"):
            return result(
                [
                    item(98, MORNING.end_ms),
                    item(9, MORNING.end_ms - 1),
                    item(8, MORNING.end_ms - 1),
                ],
                "trusted-next",
            )
        assert cursor == "trusted-next"
        return result([item(7, MORNING.start_ms + 1), item(6, MORNING.start_ms - 1)], None)

    gateway = ListingGateway(lambda: (owner[0], "fixture"), engine=httpx.MockTransport(provider))
    feed = archive.due(0)
    assert feed
    page = gateway.fetch_period(feed, Event())
    assert not archive.commit_page(
        feed, page.rows, page.cursor, observed_at=0, ordered=True, covered=page.covered
    )
    archive = Archive(archive.path)
    feed = archive.due(0)
    assert feed and feed.cursor == "trusted-next"
    page = gateway.fetch_period(feed, Event())
    assert archive.commit_page(
        feed, page.rows, page.cursor, observed_at=0, ordered=True, covered=page.covered
    )
    assert calls == [f"feed:{MORNING.end_ms}:0", f"0|{MORNING.end_ms}", "trusted-next"]
    with archive.connection() as db:
        assert [row[0] for row in db.execute("SELECT id FROM metadata ORDER BY id")] == [7, 8, 9]


@pytest.mark.parametrize(
    "branch", ["horizon", "changed", "denied", "rate-numeric", "rate-date", "rating-clamped"]
)
def test_scope_and_backoff_do_not_fall_through_to_unauthorized_reads(
    tmp_path: Path, branch: str
) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue((MORNING,), ratings=(4,))
    feed = archive.due(0)
    assert feed
    owner = [13]
    count = 0
    now = int(datetime(2026, 11, 27, tzinfo=UTC).timestamp())

    def provider(_: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        if branch == "horizon":
            return (
                result([], None) if count == 1 else result([item(1, MORNING.end_ms + 1, 4)], None)
            )
        if branch == "changed":
            owner[0] += 1
            return result([item(1, MORNING.end_ms - 1, 4)], None)
        if branch == "denied":
            return httpx.Response(403)
        if branch == "rating-clamped":
            return result([item(1, MORNING.end_ms - 1, 1)], None)
        retry = (
            "90"
            if branch == "rate-numeric"
            else format_datetime(datetime.fromtimestamp(now + 75, UTC))
        )
        return httpx.Response(429, headers={"Retry-After": retry})

    gateway = ListingGateway(
        lambda: (owner[0], "fixture"),
        engine=httpx.MockTransport(provider),
        clock=lambda: now,
    )
    with pytest.raises(GatewayError) as failed:
        gateway.fetch_period(feed, Event())
    error = failed.value
    wanted = {
        "horizon": "history-window",
        "changed": "request-canceled",
        "denied": "civitai-access-denied",
        "rate-numeric": "provider-backoff",
        "rate-date": "provider-backoff",
        "rating-clamped": "listing-rating-unverified",
    }
    assert error.label == wanted[branch]
    assert count == (2 if branch == "horizon" else 1)
    assert error.terminal == (branch in {"horizon", "rating-clamped"})
    if branch.startswith("rate-"):
        assert error.retry_in == (90 if branch == "rate-numeric" else 75)
    assert archive.overview()["records"] == 0


def test_suspicious_low_volume_retains_rows_and_retries_same_cohort(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "archive.sqlite")
    peers = [Window.on(date(2024, 11, day), "morning") for day in (1, 2)] + [
        Window.on(date(2024, 10, 31), "morning")
    ]
    seed_archive_peers(archive, peers)
    archive.queue((MORNING,), ratings=(1,))
    feed = archive.due(0, windows=(MORNING,))
    assert feed
    assert not archive.commit_page(
        feed,
        [
            Artwork(500, MORNING.start_ms + 10, rating=1),
            Artwork(501, MORNING.start_ms - 1, rating=1),
        ],
        "older",
        observed_at=0,
        ordered=True,
        covered=True,
        verify_volume=True,
    )
    assert archive.due(1799, windows=(MORNING,)) is None
    resumed = archive.due(1800, windows=(MORNING,))
    assert (
        resumed and resumed.cursor is None and resumed.watermark is None and resumed.attempts == 1
    )
    with archive.connection() as db:
        assert db.execute("SELECT 1 FROM metadata WHERE id=500").fetchone()
        assert db.execute("SELECT COUNT(*) FROM feeds WHERE status='complete'").fetchone()[0] == 3


def test_retired_cursor_reopens_only_its_checkpoint_for_a_bounded_retry(tmp_path: Path) -> None:
    from discovery_core.collection import Collection

    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue((MORNING,), ratings=(1, 2))
    initial = archive.due(0, ratings=(1,))
    assert initial
    assert not archive.commit_page(
        initial,
        [Artwork(50, MORNING.start_ms + 10, rating=1)],
        "retired",
        observed_at=0,
        ordered=True,
        covered=True,
    )
    assert len(archive.previews(["PG"])) == 0
    calls: list[str] = []

    def provider(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params["cursor"]
        calls.append(cursor)
        if cursor == "retired":
            return httpx.Response(400)
        return result([item(51, MORNING.start_ms + 10), item(5, MORNING.start_ms - 1)], None)

    clock = [datetime.fromtimestamp(0, UTC)]
    gateway = ListingGateway(lambda: (42, "fixture"), engine=httpx.MockTransport(provider))
    collection = Collection(
        archive,
        gateway.fetch,
        period_fetch=gateway.fetch_period,
        clock=lambda: clock[0],
        ratings=lambda: (1,),
    )
    assert collection.tick() == 1 and calls == ["retired"]
    assert archive.due(1799, ratings=(1,)) is None
    retry = archive.due(1800, ratings=(1,))
    assert retry and retry.cursor is None and retry.attempts == 1
    with archive.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM observed_cursor").fetchone()[0] == 0
        assert db.execute("SELECT id FROM metadata").fetchone()[0] == 50
        assert db.execute("SELECT status FROM feeds WHERE rating=2").fetchone()[0] == "queued"
    clock[0] = datetime.fromtimestamp(1800, UTC)
    assert collection.tick() == 1
    assert calls == ["retired", f"feed:{MORNING.end_ms}:0"]
    with archive.connection() as db:
        assert [row[0] for row in db.execute("SELECT id FROM metadata ORDER BY id")] == [50, 51]
        assert db.execute("SELECT status FROM feeds WHERE rating=1").fetchone()[0] == "complete"


def test_consecutive_empty_pages_are_not_complete_coverage(tmp_path: Path) -> None:
    from discovery_core.archive import CoverageError

    archive = Archive(tmp_path / "archive.sqlite")
    archive.queue((MORNING,), ratings=(1,))
    initial = archive.due(0)
    assert initial
    assert not archive.commit_page(
        initial,
        [Artwork(50, MORNING.start_ms + 10, rating=1)],
        "first",
        observed_at=0,
        ordered=True,
        covered=True,
    )
    for cursor in ("second", "third"):
        active = archive.due(0)
        assert active
        assert not archive.commit_page(
            active, [], cursor, observed_at=0, ordered=True, covered=True
        )
    active = archive.due(0)
    assert active and active.cursor == "third"
    with pytest.raises(CoverageError, match="empty-pages"):
        archive.commit_page(active, [], "fourth", observed_at=0, ordered=True, covered=True)
    assert archive.due(0) == active
    assert archive.overview()["records"] == 1
