from discovery_core.account_avatar import profile_picture


def test_profile_avatar_does_not_follow_external_pictures_or_mismatched_identity() -> None:
    assert profile_picture(
        {"id": 11, "profilePicture": {"url": "safe-media-key", "name": "a photo.png"}}, 11
    ) == ("https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/safe-media-key/width=160/a%20photo.png")
    for source in (
        "https://example.invalid/avatar.png",
        "http://image.civitai.com/a.png",
        "https://image.civitai.com/a.png?credential=synthetic",
        "https://image.civitai.com.example.invalid/a.png",
        "../untrusted",
    ):
        assert profile_picture({"id": 11, "profilePicture": {"url": source}}, 11) is None
    assert (
        profile_picture(
            {"id": 12, "profilePicture": {"url": "https://image.civitai.com/a.png"}}, 11
        )
        is None
    )
