import sqlite3
from pathlib import Path

import pytest
from discovery_core.content_mirror import ContentMirror
from discovery_core.content_policy import Switches
from discovery_core.follower_counts import FollowerCounts
from discovery_core.legacy_archive_source import LegacySourceError
from discovery_core.legacy_cache import CacheCommand, LegacyCacheTransfer
from discovery_core.social_gateway import SocialGateway


def test_legacy_caches_keep_stale_counts_and_strict_exclusions_without_granting_authority(
    tmp_path: Path,
) -> None:
    source = tmp_path / "old"
    source.mkdir()
    taste = source / "taste.sqlite3"
    with sqlite3.connect(taste) as db:
        db.executescript("""
            CREATE TABLE sync_state(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO sync_state VALUES('account_id','37'),('hidden_imported_at','2026-01-01T01:00:00Z');
            CREATE TABLE creator_followers(creator_id INTEGER, follower_count INTEGER, fetched_at TEXT);
            INSERT INTO creator_followers VALUES(75,91,'2026-01-01T01:00:00Z'),(76,41,'2026-01-01T01:00:00Z');
            CREATE TABLE hidden_creators(creator_id INTEGER, username_key TEXT);
            INSERT INTO hidden_creators VALUES(75,'Old Hidden');
            CREATE TABLE hidden_images(image_id INTEGER);
            INSERT INTO hidden_images VALUES(500);
            CREATE TABLE hidden_tags(tag_id INTEGER, tag_name TEXT);
            INSERT INTO hidden_tags VALUES(33,'old tag');
            CREATE TABLE reacted_images(image_id INTEGER);
            CREATE TABLE followed_creators(creator_id INTEGER);
            INSERT INTO followed_creators VALUES(999);
        """)
    (source / "timemachine.sqlite3").write_bytes(b"legacy-unscoped-checkpoint")
    old = taste.read_bytes()
    target = tmp_path / "new"
    clock = float(1_800_000_000)
    followers = FollowerCounts(target / "creator-followers.sqlite", lambda: clock)
    followers.record(37, [(76, "Live Name", 100)], clock)
    mirror = ContentMirror(target, SocialGateway(lambda: None))
    service = LegacyCacheTransfer(source, followers, mirror)
    with pytest.raises(LegacySourceError, match="does not match"):
        service.execute(38, CacheCommand(action="preview"), lambda: True)
    review = service.execute(37, CacheCommand(action="preview"), lambda: True)
    assert review["rebuildTimeMachine"] is True
    assert review["counts"] == {
        "followerCounts": 2,
        "hiddenCreators": 1,
        "hiddenArtwork": 1,
        "hiddenTags": 1,
        "rebuildTaste": True,
        "rebuildFollows": True,
    }
    proof = review["ticket"]
    assert isinstance(proof, str)
    count = CacheCommand(action="followers", ticket=proof)
    assert service.execute(37, count, lambda: True)["importedFollowers"] == 1
    assert service.execute(37, count, lambda: True)["importedFollowers"] == 0
    known = followers.lookup(37, [75, 76])
    assert known[75].count == 91 and not known[75].fresh(clock)
    assert known[76].count == 100 and known[76].fresh(clock)
    assert not followers.resolve(37, ["Old Hidden"]) and not followers.lookup(38, [75])
    restore = CacheCommand(action="restrictions", ticket=proof)
    assert service.execute(37, restore, lambda: True)["installedRestrictions"] is True
    assert service.execute(37, restore, lambda: True)["installedRestrictions"] is False
    assert mirror.status(37)["importState"] == "stale"
    audience, _ = mirror.audience(37, Switches(images=False, tags=False), 31)
    assert not audience.allows(500, 76, "Live Name") and not audience.allows(501, 75, "Old Hidden")
    assert audience.allows(501, 76, "Live Name")
    deny, _ = mirror.audience(38, Switches(), 31)
    assert not deny.allows(501, 76, "Live Name")
    assert (
        taste.read_bytes() == old
        and (source / "timemachine.sqlite3").read_bytes() == b"legacy-unscoped-checkpoint"
    )
