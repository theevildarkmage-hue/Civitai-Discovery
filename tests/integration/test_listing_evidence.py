from discovery_core.civitai_gateway import normalize
from discovery_core.listing_evidence import (
    complete_reaction_count,
    observed_counts,
    observed_hash,
    observed_model,
)


def test_listing_evidence_has_distinct_known_empty_and_missing() -> None:
    assert (
        observed_counts({"likeCount": False, "heartCount": -1, "laughCount": 2**31}, accrued=False)
        == {}
    )
    assert complete_reaction_count({"likeCount": 0}) is None
    assert (
        complete_reaction_count({"likeCount": 0, "heartCount": 0, "cryCount": 0, "laughCount": 0})
        == 0
    )
    assert observed_counts(
        {"likeCount": 99, "likeCountAllTime": 5, "commentCountAllTime": 3}, accrued=True
    ) == {"likeCount": 5, "commentCount": 3}
    assert observed_hash("  UcPPx|WB_N%Mn-oftRWB  ") == "UcPPx|WB_N%Mn-oftRWB"
    assert observed_hash("embedded\tspace") is None
    assert observed_hash(" ") is None


def test_supported_model_lists_legacy_labels_and_unknown_names_stay_distinct() -> None:
    assert observed_model(["Pony", "SDXL 1.0", "Pony", "Unknown"]) == "Pony | SDXL 1.0"
    assert observed_model("IllustriousSDXL 1.0") == "Illustrious | SDXL 1.0"
    assert observed_model("My Custom Pony Edition") == "My Custom Pony Edition"
    assert observed_model(["A" * 200, "Pony"]) is None
    assert observed_model(None) is None


def test_public_listing_conflicts_never_change_a_rating_or_create_a_delivery_url() -> None:
    row = {
        "id": 3,
        "createdAt": "2026-02-01T16:30:00Z",
        "username": "CreatorA",
        "userId": 42,
        "user": {"id": 42, "username": "creatorA"},
        "type": "video",
        "browsingLevel": 2,
        "nsfwLevel": "Soft",
        "url": "https://image.civitai.com/fixture/a.mp4",
        "baseModel": ["Pony", "Illustrious"],
    }
    clean = normalize(row)
    assert (clean.rating, clean.creator_id, clean.creator, clean.media_type, clean.base_model) == (
        2,
        42,
        "creatorA",
        "video",
        "Pony | Illustrious",
    )
    assert clean.availability == "available"
    assert normalize({**row, "nsfwLevel": 4}).rating is None
    assert normalize({**row, "browsingLevel": True}).rating is None
    assert normalize({**row, "user": {"id": 43, "username": "CreatorA"}}).creator is None
    assert normalize({**row, "user": {"id": 42, "username": "OtherCreator"}}).creator_id is None
    assert normalize({**row, "type": None}).media_type == "unknown"
    assert normalize({**row, "availability": "Private"}).availability == "unavailable"
    assert normalize({**row, "url": "https://elsewhere.invalid/fixture/a.mp4"}).thumbnail is None
