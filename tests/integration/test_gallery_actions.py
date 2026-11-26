from threading import Event

import httpx
import pytest
from action_fixture import ActionProvider
from discovery_core.action_transport import ActionWire
from discovery_core.gallery_actions import (
    ActionCommand,
    ActionRejected,
    ActionUncertain,
    GalleryActions,
    Target,
)
from social_fixture import OWNER, credentials


def test_actions_observe_current_state_and_never_repeat_unconfirmed_write() -> None:
    fixture = ActionProvider()
    target = Target(fixture.artwork, fixture.creator)
    service = GalleryActions(ActionWire(credentials, httpx.MockTransport(fixture)))

    def allow() -> bool:
        return True

    assert service.status(OWNER, target, allow) == {
        "following": False,
        "reactions": [],
        "changed": False,
    }
    follow = ActionCommand(kind="follow", desired=True)
    result = service.apply(OWNER, target, follow, allow)
    assert result == {"following": True, "reactions": [], "changed": True}
    assert service.apply(OWNER, target, follow, allow)["changed"] is False
    assert fixture.writes == ["user.toggleFollow"]
    fixture.interrupt = True
    heart = ActionCommand(kind="reaction", desired=True, reaction="Heart")
    with pytest.raises(ActionUncertain, match="Reload account actions"):
        service.apply(OWNER, target, heart, allow)
    assert fixture.writes == ["user.toggleFollow", "reaction.toggle"]
    assert service.status(OWNER, target, allow)["reactions"] == ["Heart"]
    assert service.apply(OWNER, target, heart, allow)["changed"] is False
    assert len(fixture.writes) == 2
    with pytest.raises(ActionRejected):
        service.apply(OWNER, Target(target.artwork, OWNER), follow, allow)


def test_revoked_approval_stops_mutation_after_provider_state_read() -> None:
    fixture = ActionProvider()
    still_valid = Event()
    still_valid.set()

    def wire(request: httpx.Request) -> httpx.Response:
        response = fixture(request)
        if request.url.path.endswith("user.getFollowingUsers"):
            still_valid.clear()
        return response

    service = GalleryActions(ActionWire(credentials, httpx.MockTransport(wire)))
    with pytest.raises(ActionRejected, match="no longer allowed"):
        service.apply(
            OWNER,
            Target(fixture.artwork, fixture.creator),
            ActionCommand(kind="follow", desired=True),
            still_valid.is_set,
        )
    assert not fixture.writes
