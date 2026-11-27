from pathlib import Path
from threading import Event

import httpx
import pytest
from discovery_core.profile_uploads import (
    ModelLabel,
    ProfileUploads,
    normalize_label,
    normalize_upload,
)
from discovery_core.social_gateway import SocialError, SocialGateway
from discovery_core.social_snapshots import SocialSnapshot, SocialSnapshots
from social_fixture import OWNER, credentials, envelope, reacted_work


def example(ident: int) -> dict[str, object]:
    return {
        "id": ident,
        "user": {"id": OWNER},
        "browsingLevel": 1,
        "createdAt": "invalid date",
        "publishedAt": "2026-08-15T00:00:00Z",
        "tags": [{"name": "Blue"}, {"name": "BLUE"}],
        "modelVersionIds": [99, 99, 100, None],
    }


def test_scoped_upload_checkpoint_survives_a_restart_and_discards_an_invalid_page(
    tmp_path: Path,
) -> None:
    path = tmp_path / "profile-uploads.sqlite"
    store = ProfileUploads(path)
    state = store.begin(OWNER, 3)
    first = normalize_upload(example(1), OWNER, 3)
    assert first.ident == 1 and first.tags == ("blue",) and first.models == (99, 100)
    assert first.created == 1786752000000
    state = store.append(state, [first], "next")
    assert state.pages == 1 and state.cursor == "next" and not state.covered
    replaced = ProfileUploads(path)
    assert replaced.begin(OWNER, 3) == state
    assert replaced.summary(OWNER + 1, 3) is None
    assert replaced.summary(OWNER, 7) is None
    second = normalize_upload(example(2), OWNER, 3)
    with pytest.raises(SocialError, match="provider-cursor"):
        replaced.append(state, [second], "next")
    partial = replaced.summary(OWNER, 3)
    assert partial is not None and partial.count == 1 and not partial.covered
    finished = replaced.append(state, [first, second], None)
    assert finished.covered and finished.pages == 0
    ready = replaced.summary(OWNER, 3)
    assert ready is not None and (ready.count, ready.tags, ready.models) == (
        2,
        {"blue": 2},
        {99: 2, 100: 2},
    )
    new = normalize_upload(example(3), OWNER, 3)
    covered = replaced.append(finished, [new, second], "do-not-follow")
    assert covered.pages == 0 and covered.cursor is None
    assert replaced.summary(OWNER, 3) is not None
    label = normalize_label({"id": 99, "modelId": 301, "model": {"name": "Sparrow"}}, 99)
    assert label == ModelLabel(301, "Sparrow", None)
    replaced.label(OWNER, 99, label)
    assert ProfileUploads(path).labels(OWNER, (99,)) == {99: label}
    assert ProfileUploads(path).labels(OWNER + 1, (99,)) == {}
    replaced.erase(OWNER)
    assert replaced.summary(OWNER, 3) is None
    assert replaced.labels(OWNER, (99,)) == {}


def test_normalized_uploads_reject_scope_mismatch_and_do_not_guess_a_label() -> None:
    with pytest.raises(SocialError, match="account-unavailable"):
        normalize_upload(example(1), OWNER + 1, 3)
    with pytest.raises(SocialError, match="profile-level"):
        normalize_upload({**example(1), "browsingLevel": 8}, OWNER, 3)
    assert normalize_label({"id": 100, "name": "Unexpected"}, 99) is None


def test_confirmed_profile_follow_survives_an_overlapping_activity_import(tmp_path: Path) -> None:
    listing = Event()
    release = Event()

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("user.getFollowingUsers"):
            return envelope([71])
        listing.set()
        assert release.wait(4)
        return envelope({"items": [reacted_work()], "nextCursor": None})

    prior = SocialSnapshot(
        owner=OWNER,
        generation="1" * 32,
        completed=99,
        followed=frozenset({71}),
        reacted=frozenset({73}),
        names=frozenset({"maple"}),
        works=1,
    )
    path = tmp_path / "current.json"
    path.write_text(prior.model_dump_json(), encoding="utf-8")
    gateway = SocialGateway(credentials, httpx.MockTransport(provider))
    social = SocialSnapshots(path, gateway, lambda: 100)
    with social.running():
        social.begin(OWNER, lambda: True)
        try:
            assert listing.wait(4)
            assert social.apply_confirmed_follow(OWNER + 1, prior.generation, 73, True) is None
            updated = social.apply_confirmed_follow(OWNER, prior.generation, 73, True)
            assert updated is not None and updated.followed == frozenset({71, 73})
            assert SocialSnapshots(path, gateway).read(OWNER)[0] == updated
        finally:
            release.set()
        assert social.worker is not None
        social.worker.join(4)
        current, _ = social.read(OWNER)
        assert current is not None and current.generation != prior.generation
        assert current.followed == frozenset({71, 73})
