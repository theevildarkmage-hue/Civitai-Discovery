import json
import sqlite3
import time
from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core import profile_scan
from discovery_core.profile_import import CHECKPOINT_AGE, ImportProgress, ProfileImport
from discovery_core.profile_scan import ProfileScan
from discovery_core.social_gateway import ReactionPage, SocialError, SocialGateway
from social_fixture import envelope


def test_profile_scan_reopens_at_cursor_50000_and_reconciles_without_a_page_list(
    tmp_path: Path,
) -> None:
    path = tmp_path / "profile.sqlite"
    scan = ProfileScan(ProfileImport(path))
    original = scan.begin(42, "active-approval", 100)
    state = original
    for start in range(1, 50_001, 100):
        ids = range(start, start + 100)
        state = scan.append(
            state,
            ([(ident, 601, "Fixture Artist", frozenset({"Heart"})) for ident in ids], start + 99),
            100 + start // 100,
        )
    assert state.cursor == 50_000 and state.works == 50_000 and state.pages == 500
    with pytest.raises(SocialError, match="snapshot-incomplete"):
        scan.reaction_totals(state)
    resumed = ProfileScan(ProfileImport(path))
    assert resumed.begin(42, "active-approval", 605) == state
    calls: list[int] = []

    def transport(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.url.path.endswith("/image.getInfinite")
        assert request.headers["authorization"] == "Bearer fixture-profile-scan"
        assert "cookie" not in request.headers
        fields = json.loads(request.url.params["input"])["json"]
        assert fields["limit"] == 100 and fields["cursor"] == 50_000
        calls.append(fields["cursor"])
        if len(calls) == 1:
            return httpx.Response(503)
        return envelope(
            {
                "items": [
                    {
                        "id": artwork,
                        "user": {"id": creator, "username": "Fixture Artist"},
                        "reactions": [{"userId": 42, "reaction": reaction}],
                    }
                    for artwork, creator, reaction in [(1, 601, "Dislike"), (50_001, 602, "Laugh")]
                ],
                "nextCursor": None,
            }
        )

    gateway = SocialGateway(lambda: (42, "fixture-profile-scan"), httpx.MockTransport(transport))

    def advance() -> object:
        return resumed.fetch_window(
            gateway, state, Event(), lambda: True, lambda: 606, time.monotonic() + 3
        )

    with pytest.raises(SocialError, match="provider-busy"):
        advance()
    assert resumed.begin(42, "active-approval", 606) == state
    done = resumed.fetch_window(
        gateway, state, Event(), lambda: True, lambda: 606, time.monotonic() + 3
    )
    assert calls == [50_000, 50_000]
    assert done.generation == original.generation and done.complete
    assert done.works == 50_001 and done.pages == 501
    assert resumed.reaction_totals(done) == {"Dislike": 1, "Heart": 49_999, "Laugh": 1}
    accepted = resumed.publish(done, 607, frozenset({601}))
    assert resumed.published(42) == accepted
    assert resumed.published(17) is None
    assert accepted.reactions == {"Dislike": 1, "Heart": 49_999, "Laugh": 1}
    assert resumed.creator_counts(accepted, (601, 602, 999)) == {601: (50_000, 49_999), 602: (1, 1)}
    later = resumed.begin(42, "active-approval", 608)
    assert later.pages == 0 and later.generation != done.generation
    assert resumed.published(42) == accepted
    slim = resumed.append(later, ([(1, 601, None, frozenset({"Like"}))], None), 609)
    with pytest.raises(SocialError, match="snapshot-shrank"):
        resumed.publish(slim, 610, frozenset({601}))
    assert resumed.published(42) == accepted
    assert path.stat().st_size < 8 * 1024 * 1024
    with resumed.connect() as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_cursor_and_row_update_are_atomic_and_retired_scans_cannot_restore_data(
    tmp_path: Path,
) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    state = scan.begin(42, "approved", 100)
    state = scan.append(state, ([(1, 9, None, frozenset({"Heart"}))], 10), 101)
    with pytest.raises(SocialError, match="provider-cursor"):
        scan.append(state, ([(2, 9, None, frozenset())], "10"), 102)
    with pytest.raises(SocialError, match="provider-shape"):
        scan.append(
            state,
            ([(2, 9, None, frozenset()), (1, 19, None, frozenset({"Like"}))], 20),
            102,
        )
    assert scan.begin(42, "approved", 102) == state
    with scan.connect() as db:
        assert db.execute("SELECT artwork FROM reaction_scan_work").fetchall() == [(1,)]
        assert db.execute("SELECT next FROM reaction_scan_cursor").fetchall() == [("10",)]

    prior = state
    for cursor in (20, 30):
        state = scan.append(state, ([(1, 9, None, frozenset({"Like"}))], cursor), 102)
    with pytest.raises(SocialError, match="provider-cursor"):
        scan.append(state, ([(1, 9, None, frozenset({"Like"}))], 40), 103)
    assert scan.begin(42, "approved", 103) == state
    other = scan.begin(17, "their-scope", 104)
    assert other.pages == 0 and other.generation != prior.generation
    for retired in (prior, state):
        with pytest.raises(SocialError, match="account-unavailable"):
            scan.append(retired, ([], None), 104)
    with scan.connect() as db:
        assert db.execute("SELECT artwork FROM reaction_scan_work").fetchall() == []
    scan.clear(42)
    assert scan.begin(17, "their-scope", 105) == other
    with pytest.raises(SocialError, match="snapshot-expired"):
        scan.append(other, ([], None), 104 + CHECKPOINT_AGE)


def test_profile_scan_keeps_the_same_cursor_after_a_durable_write_failure(tmp_path: Path) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    current = scan.begin(42, "approved", 100)
    with scan.connect() as db:
        db.execute(
            "CREATE TRIGGER fixture_disk_failure BEFORE UPDATE ON reaction_scan "
            "BEGIN SELECT RAISE(ABORT, 'fixture update denied'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture update denied"):
        scan.append(current, ([(1, 9, None, frozenset({"Like"}))], 10), 101)
    assert scan.begin(42, "approved", 101) == current
    with scan.connect() as db:
        assert db.execute("SELECT artwork FROM reaction_scan_work").fetchall() == []
        db.execute("DROP TRIGGER fixture_disk_failure")
    retried = scan.append(current, ([(1, 9, None, frozenset({"Like"}))], 10), 101)
    assert retried.cursor == 10 and retried.works == 1


def test_publication_replacement_is_atomic_and_cannot_be_read_through_an_old_receipt(
    tmp_path: Path,
) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    original = scan.begin(42, "approved", 100)
    original = scan.append(original, ([(1, 9, None, frozenset({"Heart"}))], None), 101)
    old = scan.publish(original, 102, frozenset())
    current = scan.begin(42, "approved", 103)
    current = scan.append(current, ([(1, 9, None, frozenset({"Dislike"}))], None), 104)
    with scan.connect() as db:
        db.execute(
            "CREATE TRIGGER fixture_projection_failure BEFORE INSERT ON reaction_creator "
            "BEGIN SELECT RAISE(ABORT, 'fixture projection denied'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture projection denied"):
        scan.publish(current, 105, frozenset())
    assert scan.published(42) == old
    assert scan.creator_counts(old, (9,)) == {9: (1, 1)}
    with scan.connect() as db:
        db.execute("DROP TRIGGER fixture_projection_failure")
    new = scan.publish(current, 105, frozenset())
    assert scan.creator_counts(old, (9,)) == {}
    assert scan.creator_counts(new, (9,)) == {9: (1, 0)}
    scan.clear(17, forget=True)
    assert scan.published(42) == new
    scan.clear(42, forget=True)
    assert scan.published(42) is None and scan.creator_counts(new, (9,)) == {}


def test_bounded_worker_yields_and_canceled_network_reply_has_no_write_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert profile_scan.PROFILE_WINDOW_PAGES == 128 and profile_scan.PROFILE_PAGE_LIMIT == 10_000
    monkeypatch.setattr(profile_scan, "PROFILE_WINDOW_PAGES", 2)
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    start = scan.begin(42, "approved", 100)
    stop = Event()
    requested: list[int | None] = []

    def transport(request: httpx.Request) -> httpx.Response:
        query = json.loads(request.url.params["input"])["json"]
        cursor = query.get("cursor")
        requested.append(cursor)
        if cursor == 2:
            stop.set()
        return envelope(
            {
                "items": [
                    {
                        "id": (cursor or 0) + 1,
                        "user": {"id": 10, "username": "Fixture"},
                        "reactions": [{"userId": 42, "reaction": "Like"}],
                    }
                ],
                "nextCursor": (cursor or 0) + 1,
            }
        )

    gateway = SocialGateway(lambda: (42, "fixture-profile-scan"), httpx.MockTransport(transport))
    bounded = scan.fetch_window(
        gateway, start, stop, lambda: True, lambda: 101, time.monotonic() + 3
    )
    assert requested == [None, 1] and bounded.cursor == 2 and bounded.pages == 2
    assert scan.published(42) is None
    with pytest.raises(SocialError, match="request-budget|account-unavailable"):
        scan.fetch_window(gateway, bounded, stop, lambda: True, lambda: 102, time.monotonic() + 3)
    assert requested == [None, 1, 2] and scan.begin(42, "approved", 103) == bounded
    assert scan.published(42) is None


def test_oversized_checkpoint_or_publication_payload_is_not_parsed(tmp_path: Path) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    prior = scan.begin(42, "approved", 100)
    with scan.connect() as db:
        db.execute("UPDATE reaction_scan SET cursor=?", ('"' + "X" * 30_000 + '"',))
    newer = scan.begin(42, "approved", 101)
    assert newer.generation != prior.generation and newer.pages == 0
    newer = scan.append(newer, ([(1, 9, None, frozenset({"Heart"}))], None), 102)
    scan.publish(newer, 103, frozenset())
    with scan.connect() as db:
        db.execute("UPDATE reaction_publication SET reactions=?", ("[" * 2_000,))
    with pytest.raises(SocialError, match="snapshot-shape"):
        scan.published(42)


def test_publication_picks_first_observed_creator_name_and_only_positive_aliases(
    tmp_path: Path,
) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    state = scan.begin(42, "approved", 100)
    state = scan.append(
        state,
        (
            [
                (800, 22, "First spelling", frozenset({"Heart"})),
                (4, 22, "StraßeMaker", frozenset({"Like"})),
                (13, 25, "No positive evidence", frozenset({"Dislike"})),
            ],
            10,
        ),
        101,
    )
    state = scan.append(state, ([(800, 22, "Updated spelling", frozenset({"Dislike"}))], None), 102)
    published = scan.publish(state, 103, frozenset())
    assert scan.creator_names(published, (22, 25, 999)) == {
        22: "Updated spelling",
        25: "No positive evidence",
    }
    assert scan.positive_aliases(
        published,
        (
            "STRASSEM AKER",
            "STRASSEMAKER",
            "Updated spelling",
            "First spelling",
            "No positive evidence",
        ),
    ) == {"strassemaker"}


def test_follows_are_verified_and_published_with_reactions_in_one_generation(
    tmp_path: Path,
) -> None:
    scan = ProfileScan(ProfileImport(tmp_path / "profile.sqlite"))
    initial = scan.begin(42, "approved", 100)
    initial = scan.append(initial, ([(1, 9, None, frozenset({"Like"}))], None), 101)
    old = scan.publish(initial, 102, frozenset(range(88, 118)))
    assert old.following_count == 30

    refresh = scan.begin(42, "approved", 103)
    refresh = scan.append(refresh, ([(1, 9, None, frozenset({"Heart"}))], None), 104)
    calls: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.url.path.endswith(
            "/user.getFollowingUsers"
        )
        assert request.headers["authorization"] == "Bearer fixture-profile-scan"
        calls.append(request.method)
        if len(calls) == 1:
            return httpx.Response(503)
        return envelope({"following": [{"id": item} for item in range(89, 118)] + [500]})

    gateway = SocialGateway(lambda: (42, "fixture-profile-scan"), httpx.MockTransport(transport))
    with pytest.raises(SocialError, match="provider-busy"):
        gateway.following_snapshot(42, Event(), time.monotonic() + 2, lambda: True)
    assert scan.published(42) == old and scan.followed(old) == set(range(88, 118))
    with pytest.raises(SocialError, match="snapshot-shrank"):
        scan.publish(refresh, 105, frozenset({100}))
    assert scan.published(42) == old
    followed = gateway.following_snapshot(42, Event(), time.monotonic() + 2, lambda: True)
    published = scan.publish(refresh, 106, followed)
    assert published.reactions == {"Heart": 1} and scan.followed(published) == followed
    assert scan.followed(old) == set() and scan.published(17) is None
    assert not scan.apply_confirmed_follow(42, old.generation, 600, True)
    assert not scan.apply_confirmed_follow(17, published.generation, 600, True)
    assert scan.apply_confirmed_follow(42, published.generation, 600, True)
    assert scan.apply_confirmed_follow(42, published.generation, 600, True)
    assert scan.apply_confirmed_follow(42, published.generation, 89, False)
    assert scan.followed(published) == (followed - {89}) | {600}
    renewed = scan.published(42)
    assert renewed is not None and renewed.following_count == 30 and calls == ["GET", "GET"]


def test_adopting_an_existing_page_journal_is_owner_bound_and_atomic(tmp_path: Path) -> None:
    legacy = ProfileImport(tmp_path / "profile.sqlite")
    original: ReactionPage = ([(1, 9, "Fixture", frozenset({"Heart"}))], 10)
    updated: ReactionPage = ([(1, 9, "Fixture", frozenset({"Dislike"}))], 20)
    legacy.append(42, ImportProgress(1, 1, 0), 101, original)
    legacy.append(42, ImportProgress(2, 1, 0), 102, updated)
    scan = ProfileScan(legacy)
    absent = scan.begin(17, "their-scope", 103)
    assert scan.adopt_legacy(absent, 103) == absent
    current = scan.begin(42, "approved", 104)
    with scan.connect() as db:
        db.execute(
            "CREATE TRIGGER fixture_conversion_failure BEFORE UPDATE ON reaction_scan_work "
            "BEGIN SELECT RAISE(ABORT, 'conversion denied'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="conversion denied"):
        scan.adopt_legacy(current, 104)
    assert scan.begin(42, "approved", 104) == current
    with scan.connect() as db:
        assert db.execute("SELECT count(*) FROM reaction_pages WHERE owner=42").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM reaction_scan_work").fetchone() == (0,)
        db.execute("DROP TRIGGER fixture_conversion_failure")
    migrated = scan.adopt_legacy(current, 104)
    assert migrated.cursor == 20 and migrated.pages == 2 and migrated.works == 1
    assert migrated.saved == 102 and migrated.generation == current.generation
    assert legacy.progress(42, 104) is None
    assert scan.adopt_legacy(migrated, 105) == migrated
    completed = scan.append(migrated, ([], None), 105)
    assert scan.reaction_totals(completed) == {"Dislike": 1}
