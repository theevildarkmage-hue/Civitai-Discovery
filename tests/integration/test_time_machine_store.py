from dataclasses import replace
from pathlib import Path

import pytest
from discovery_core.archive import Artwork
from discovery_core.time_machine import (
    HistoryConflict,
    HistoryCreatorUnavailable,
    HistoryCursor,
    TimeMachine,
)
from social_fixture import OWNER


def item(ident: int, owner: int = 11, name: str = "Aster", rating: int | None = 1) -> Artwork:
    return Artwork(
        ident,
        ident * 100,
        name,
        creator_id=owner,
        rating=rating,
        media_type="image",
        availability="available",
    )


def test_oldest_first_walk_refills_and_keeps_position_separate_from_filters(tmp_path: Path) -> None:
    file = tmp_path / "time-machine.sqlite"
    initial = TimeMachine(file)
    follows = frozenset({11, 22})
    assert initial.todo(OWNER, follows, ("PG",), None, 12) == (11, 22)
    check = HistoryCursor(OWNER, 11, "Aster", None, False, 0)
    assert initial.put(check, (item(1), item(2, rating=16), item(3, rating=None)), "a") == 3
    initial.put(HistoryCursor(OWNER, 22, "Birch", None, False, 0), (item(4, 22, "Birch"),), None)

    def keys(machine: TimeMachine, ratings: tuple[str, ...] = ("PG",)) -> list[int]:
        cards = machine.cards(OWNER, follows, ratings, None, 0)["cards"]
        assert isinstance(cards, list)
        return [row["id"] for row in cards]

    assert keys(initial) == [1, 4]
    assert not initial.advance(OWNER, follows, ("PG",), None, 2)
    assert keys(initial, ("XXX",)) == [2]
    assert keys(initial) == [1, 4]
    assert initial.advance(OWNER, follows, ("PG",), None, 1)
    reopened = TimeMachine(file)
    assert reopened.todo(OWNER, follows, ("PG",), None, 12) == (11,)
    assert keys(reopened) == [4]
    current = reopened.checkpoint(OWNER, 11)
    assert current is not None and current.cursor == "a"
    with pytest.raises(HistoryConflict):
        reopened.put(current, (item(9),), "a")
    assert reopened.checkpoint(OWNER, 11) == current
    with pytest.raises(HistoryConflict):
        reopened.put(current, (item(9, owner=22),), None)
    assert reopened.put(current, (item(1), item(9)), None) == 1
    assert keys(reopened) == [4, 9]
    assert reopened.artwork(OWNER + 1, follows, ("PG",), None, 9) is None
    assert reopened.artwork(OWNER, frozenset({22}), ("PG",), None, 9) is None
    assert reopened.advance(OWNER, follows, ("PG",), None, 9)
    assert reopened.todo(OWNER, follows, ("PG",), None, 12) == ()
    assert keys(reopened) == [4]


def test_creator_suggestions_are_local_ordered_and_count_only_eligible_work(tmp_path: Path) -> None:
    store = TimeMachine(tmp_path / "history.sqlite")
    follows = frozenset({11, 22, 33, 44})
    source = "https://image.civitai.com/fixture/cover.png"
    store.put(
        HistoryCursor(OWNER, 11, "Straße_Art", None, False, 0),
        (replace(item(1, 11, "Straße_Art"), thumbnail=source), item(2, 11, "Straße_Art", 16)),
        "pending",
    )
    store.put(
        HistoryCursor(OWNER, 22, "A_Strasse", None, False, 0),
        (item(3, 22, "A_Strasse"),),
        None,
    )
    store.put(
        HistoryCursor(OWNER, 33, "StrassePrivate", None, False, 0),
        (item(4, 33, "StrassePrivate", 16),),
        None,
    )
    store.put(
        HistoryCursor(OWNER + 1, 44, "StrasseOther", None, False, 0),
        (item(5, 44, "StrasseOther"),),
        None,
    )
    assert store.advance(OWNER, follows, ("PG",), None, 1)
    assert store.search(OWNER, follows, ("PG",), None, " STRASSE ") == [
        {"id": 11, "name": "Straße_Art", "knownCount": 1, "seenCount": 1, "complete": False},
        {"id": 22, "name": "A_Strasse", "knownCount": 1, "seenCount": 0, "complete": True},
    ]
    assert [row["id"] for row in store.search(OWNER, follows, ("PG",), None, "strasse_")] == [11]
    assert store.search(OWNER, frozenset({11}), ("XXX",), None, "stra") == [
        {"id": 11, "name": "Straße_Art", "knownCount": 1, "seenCount": 0, "complete": False},
    ]
    assert store.search(
        OWNER, follows, ("PG",), None, "strasse", frozenset({(1, source, "image")})
    ) == [
        {"id": 22, "name": "A_Strasse", "knownCount": 1, "seenCount": 0, "complete": True},
    ]
    with pytest.raises(HistoryCreatorUnavailable):
        store.creator_page(OWNER, frozenset({11}), ("PG",), None, 22, None)


def test_history_advance_cannot_select_another_owners_first_work(tmp_path: Path) -> None:
    store = TimeMachine(tmp_path / "history.sqlite")
    store.put(HistoryCursor(OWNER, 11, "Aster", None, False, 0), (item(2),), None)
    store.put(HistoryCursor(OWNER + 1, 11, "Aster", None, False, 0), (item(1),), None)
    following = frozenset({11})
    assert not store.advance(OWNER, following, ("PG",), None, 1)
    assert store.advance(OWNER, following, ("PG",), None, 2)
    assert store.advance(OWNER + 1, following, ("PG",), None, 1)


def test_unordered_provider_history_page_cannot_publish_or_advance_cursor(tmp_path: Path) -> None:
    store = TimeMachine(tmp_path / "history.sqlite")
    cursor = HistoryCursor(OWNER, 11, "Aster", None, False, 0)
    assert store.checkpoint(OWNER, 11) is None
    with pytest.raises(HistoryConflict):
        store.put(cursor, (item(3), item(2)), "next")
    assert store.checkpoint(OWNER, 11) is None
    assert store.put(cursor, (item(2), item(3)), "next") == 2


def test_selected_unfollowed_creator_cannot_advance_another_local_walk(tmp_path: Path) -> None:
    store = TimeMachine(tmp_path / "history.sqlite")
    store.put(HistoryCursor(OWNER, 11, "Aster", None, False, 0), (item(1),), None)
    store.put(HistoryCursor(OWNER, 22, "Birch", None, False, 0), (item(2, 22, "Birch"),), None)
    assert not store.advance(OWNER, frozenset({11}), ("PG",), None, 2, selected_creator=22)
    assert store.advance(OWNER, frozenset({11, 22}), ("PG",), None, 2, selected_creator=22)
