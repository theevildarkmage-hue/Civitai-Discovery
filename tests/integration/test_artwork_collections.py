import json

import httpx
import pytest
from discovery_core.artwork_collections import ArtworkCollections
from discovery_core.gallery_actions import ActionRejected, ActionUncertain
from discovery_core.identity_models import CivitaiPermission
from discovery_core.social_gateway import SocialError
from social_fixture import envelope

OWNER = 27


def test_collections_revalidate_the_owner_selection_and_use_separate_grants() -> None:
    calls: list[str] = []
    permits: set[CivitaiPermission] = {"collections_read"}
    allowed = True
    revoke_after_read = False

    def credential(owner: int, capability: CivitaiPermission) -> tuple[int, str] | None:
        if owner == OWNER and capability in permits:
            return owner, f"authorized-{capability}"
        return None

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal allowed
        assert request.url.host == "civitai.red"
        action = request.url.path.rsplit("/", 1)[-1]
        calls.append(action)
        if action == "collection.getAllUser":
            assert request.method == "GET"
            assert request.headers["authorization"] == "Bearer authorized-collections_read"
            assert json.loads(request.url.params["input"]) == {
                "json": {
                    "permissions": ["ADD", "ADD_REVIEW"],
                    "type": "Image",
                    "includeActiveContests": False,
                }
            }
            if revoke_after_read:
                allowed = False
            return envelope(
                [
                    {"id": 12, "name": "Favorites", "userId": OWNER, "read": "Private"},
                    {"id": 13, "name": "Someone else's", "userId": OWNER + 1, "read": "Public"},
                    {"id": 14, "name": None, "userId": OWNER},
                ]
            )
        assert action == "collection.saveItem" and request.method == "POST"
        assert request.headers["authorization"] == "Bearer authorized-collections_write"
        assert json.loads(request.content) == {
            "json": {
                "type": "Image",
                "imageId": 99,
                "collections": [{"collectionId": 12, "userId": OWNER, "read": "Private"}],
                "removeFromCollectionIds": [],
            }
        }
        return envelope({"status": "added"})

    actions = ArtworkCollections(credential, httpx.MockTransport(upstream))
    assert actions.list(OWNER, lambda: allowed) == [
        {"id": 12, "name": "Favorites"},
        {"id": 14, "name": "Untitled collection"},
    ]
    with pytest.raises(ActionRejected):
        actions.add(OWNER, 99, 12, lambda: allowed)
    assert calls == ["collection.getAllUser"] * 2
    permits.add("collections_write")
    with pytest.raises(ActionRejected):
        actions.add(OWNER, 99, 13, lambda: allowed)
    assert calls == ["collection.getAllUser"] * 3
    assert actions.add(OWNER, 99, 12, lambda: allowed) == {
        "collectionName": "Favorites",
        "added": True,
    }
    revoke_after_read = True
    with pytest.raises(ActionRejected):
        actions.add(OWNER, 99, 12, lambda: allowed)
    assert calls == ["collection.getAllUser"] * 4 + ["collection.saveItem", "collection.getAllUser"]
    with pytest.raises(SocialError):
        actions.list(OWNER + 1, lambda: True)
    assert calls.count("collection.saveItem") == 1


def test_an_uncertain_collection_write_is_never_replayed() -> None:
    calls: list[str] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "GET":
            return envelope([{"id": 12, "userId": OWNER}])
        raise httpx.ReadTimeout("no confirmation", request=request)

    actions = ArtworkCollections(lambda owner, _: (owner, "fixture"), httpx.MockTransport(upstream))
    with pytest.raises(ActionUncertain, match="Check the collection"):
        actions.add(OWNER, 99, 12, lambda: True)
    assert calls == ["GET", "POST"]
