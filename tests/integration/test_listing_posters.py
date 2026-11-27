from pathlib import Path
from threading import Event

import httpx
from discovery_core.archive import Archive, Artwork, Window
from discovery_core.civitai_gateway import ListingGateway, normalize
from discovery_core.listing_posters import ListingPosterHints, bounded_poster
from gallery_fixture import DAY
from social_fixture import OWNER, credentials

SOURCE = "https://image.civitai.com/key/video/original=true/clip.mp4"
HINT = "https://image.civitai.com/key/stills/anim=false,optimized=true/poster.jpeg"
STILL = HINT.replace("/poster.jpeg", ",width=768/poster.jpeg")


def listing(ident: int = 4, thumbnail: str = HINT, **change: object) -> dict[str, object]:
    return {
        "id": ident,
        "type": "video",
        "createdAt": "2024-11-03T16:00:00Z",
        "username": "Fixture",
        "userId": 421,
        "url": SOURCE,
        "thumbnail": {"url": thumbnail},
        "browsingLevel": 1,
        **change,
    }


def test_poster_hints_are_bounded_by_verified_owner_source_rating_and_age() -> None:
    clock = [1.0]
    hints = ListingPosterHints(max_entries=2, max_bytes=4096, ttl=10, clock=lambda: clock[0])

    def accept(raw: dict[str, object], mask: int) -> None:
        hints.capture(OWNER, mask, [raw], (normalize(raw),))

    accept(listing(), 3)
    assert hints.lookup(OWNER, 4, SOURCE, frozenset({1})) is None
    assert hints.lookup(OWNER, 4, SOURCE, frozenset({1, 2})) == STILL
    assert hints.lookup(OWNER + 1, 4, SOURCE, frozenset({1, 2})) is None
    assert hints.lookup(OWNER, 4, SOURCE + "changed", frozenset({1, 2})) is None
    accept(listing(5), 1)
    accept(listing(6), 1)
    assert hints.lookup(OWNER, 4, SOURCE, frozenset({1, 2})) is None
    assert hints.lookup(OWNER, 6, SOURCE, frozenset({1})) == STILL
    assert len(hints.entries) == 2 and hints.bytes <= 4096
    clock[0] += 10
    assert hints.lookup(OWNER, 6, SOURCE, frozenset({1})) is None
    tiny = ListingPosterHints(max_bytes=5)
    raw = listing()
    tiny.capture(OWNER, 1, [raw], (normalize(raw),))
    assert not tiny.entries

    for bad in (
        HINT + "?signature=synthetic",
        HINT + "#anchor",
        HINT.replace("https://", "http://"),
        HINT.replace("image.civitai.com", "image.civitai.com.invalid"),
        HINT.replace("https://", "https://fixture" + "@"),
        HINT.replace("image.civitai.com", "image.civitai.com:8443"),
        HINT + "\n",
    ):
        assert bounded_poster(bad) is None
        accept(listing(12, bad), 1)
    for raw in (listing(12, type="image"), listing(12, browsingLevel=16)):
        accept(raw, 1)
    assert hints.lookup(OWNER, 12, SOURCE, frozenset({1})) is None
    assert bounded_poster("https://image.civitai.com/opaque/still.jpeg") == (
        "https://image.civitai.com/opaque/still.jpeg"
    )


def test_existing_listing_request_adds_a_nonpersistent_hint_only(tmp_path: Path) -> None:
    hits: list[str] = []
    item = listing()

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red" and request.method == "GET"
        hits.append(request.url.params["browsingLevel"])
        return httpx.Response(200, json={"items": [item], "metadata": {}})

    gateway = ListingGateway(credentials, engine=httpx.MockTransport(provider))
    archive = Archive(tmp_path / "archive.sqlite")
    window = Window.on(DAY, "morning")
    archive.queue([window])
    feed = archive.due(0)
    assert feed is not None
    page = gateway.fetch(1, None, Event())
    assert page.rows == (normalize(item),)
    assert hits == ["1"]
    assert gateway.poster_hints.lookup(OWNER, 4, SOURCE, frozenset({1})) == STILL
    row: Artwork = page.rows[0]
    assert row.thumbnail == SOURCE and row.rating == 1
    archive.commit_page(feed, page.rows, page.cursor, observed_at=1, ordered=True, covered=True)
    with archive.connection() as db:
        stored = db.execute("SELECT thumbnail FROM metadata WHERE id=4").fetchone()
    assert stored is not None and stored[0] == SOURCE
    assert gateway.fetch(1, None, Event()) == page and hits == ["1"]
