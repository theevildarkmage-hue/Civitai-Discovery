from discovery_core.profile_summary import gallery_reaction_badges, worth_creators
from discovery_core.social_snapshots import SocialSnapshot
from social_fixture import OWNER


def test_card_badge_and_dashboard_never_recover_a_conflicting_creator_from_alias() -> None:
    snapshot = SocialSnapshot(
        owner=OWNER,
        generation="f" * 32,
        completed=10,
        followed=frozenset({503}),
        reacted=frozenset({501, 502, 503, 504, 505, 506, 507}),
        names=frozenset(),
        works=58,
        creator_names={
            501: "OftenReacted",
            502: "Nine",
            503: "Followed",
            504: "Four",
            505: "Five",
            506: "Duplicate",
            507: "DUPLICATE",
            OWNER: "Self",
        },
        reaction_counts={501: 10, 502: 9, 503: 12, 504: 4, 505: 5, 506: 9, 507: 9, OWNER: 20},
    )
    assert gallery_reaction_badges(
        snapshot,
        (
            (101, "Recent Rename", 501),
            (102, "NINE", None),
            (103, "Followed", 503),
            (104, "Four", 504),
            (105, "Five", 505),
            (106, "Duplicate", None),
            (107, "OftenReacted", 559),
            (108, "Self", OWNER),
            (109, "Unknown", None),
        ),
    ) == {101: 10, 102: 9, 105: 5}
    assert [row["id"] for row in worth_creators(snapshot, lambda *_: True)] == [501]
    assert worth_creators(snapshot, lambda ident, _name: ident != 501) == []
