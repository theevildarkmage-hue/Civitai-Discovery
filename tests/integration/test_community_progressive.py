from dataclasses import replace
from threading import Event, Thread

import pytest
from community_notice_fixture import SCOPE, Feed, Metadata, row
from discovery_core.community import Community
from discovery_core.community_wire import CommunityError


def test_continuation_publishes_only_prepared_cards_under_the_original_receipt() -> None:
    feed = Feed()
    feed.rows[None] = ([row(i) for i in (1, 2, 3, 4, 5, 6, 10, 8)], "100")
    service = Community(feed, Metadata())
    first = service.page(SCOPE, None, lambda: True, progressive=True)
    assert first["canPrepare"] is True and first["canAppend"] is False
    prior = service.pages[SCOPE.app]
    assert list(prior.cards) == [1, 2, 3, 4]
    assert isinstance(key := first["resumeKey"], str)
    with pytest.raises(CommunityError, match="expired"):
        service.page(SCOPE, "100", lambda: True, append=True)
    with pytest.raises(CommunityError, match="expired"):
        service.media(SCOPE, 5, None)
    with pytest.raises(CommunityError, match="expired"):
        service.prepare(replace(SCOPE, approval="different"), key, lambda: True)
    with pytest.raises(CommunityError, match="expired"):
        service.prepare(replace(SCOPE, owner=8), key, lambda: True)
    with pytest.raises(CommunityError, match="expired"):
        service.prepare(SCOPE, key, lambda: False)
    assert feed.calls == [None]

    ready = service.prepare(SCOPE, key, lambda: True)
    assert ready["state"] == "ready" and ready["canAppend"] is True
    current = service.pages[SCOPE.app]
    assert list(current.cards) == [1, 2, 3, 4, 5, 6, 8]
    assert current.expires == prior.expires and current.resume_key == key
    assert current.next_cursor == "100" and current.requested_pages == 1
    assert feed.calls == [None]
    assert service.resume(SCOPE, key, lambda: True)["canPrepare"] is False
    with pytest.raises(CommunityError, match="expired"):
        service.prepare(SCOPE, key, lambda: True)
    with pytest.raises(CommunityError, match="expired"):
        service.media(SCOPE, 10, None)


def test_delayed_preparation_cannot_paint_a_retired_presentation() -> None:
    feed = Feed()
    feed.rows[None] = ([row(i) for i in range(1, 9)], None)
    service = Community(feed, Metadata())
    first = service.page(SCOPE, None, lambda: True, progressive=True)
    assert isinstance(key := first["resumeKey"], str)
    entered, released = Event(), Event()
    errors: list[str] = []

    def allowed() -> bool:
        if not entered.is_set():
            entered.set()
            assert released.wait(3)
        return True

    def continue_page() -> None:
        try:
            service.prepare(SCOPE, key, allowed)
        except CommunityError as error:
            errors.append(error.code)

    worker = Thread(target=continue_page)
    worker.start()
    try:
        assert entered.wait(2)
        with pytest.raises(CommunityError, match="busy"):
            service.prepare(SCOPE, key, lambda: True)
        assert service.media(SCOPE, 1, None)[1] == "image"
        feed.rows[None] = ([row(9)], None)
        fresh = service.page(SCOPE, None, lambda: True)
        assert fresh["resumeKey"] != key
    finally:
        released.set()
        worker.join(4)
    assert not worker.is_alive()
    assert errors == ["expired"]
    assert list(service.pages[SCOPE.app].cards) == [9]
