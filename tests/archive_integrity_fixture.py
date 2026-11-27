from datetime import date

from discovery_core.archive import Archive, Artwork, Window

DAY = date(2024, 11, 3)


def corrupt_segment(archive: Archive) -> tuple[Window, Window]:
    morning, evening = Window.on(DAY, "morning"), Window.on(DAY, "evening")
    archive.queue((morning, evening), ratings=(1,))
    for ident, window in enumerate((morning, evening), 1):
        feed = archive.due(0, windows=(window,))
        assert feed is not None
        assert archive.commit_page(
            feed,
            (
                Artwork(
                    ident,
                    window.start_ms + 5000,
                    f"Fixture Creator {ident}",
                    media_type="image",
                    rating=1,
                    availability="available",
                ),
                Artwork(100 + ident, window.start_ms - 1, rating=1),
            ),
            None,
            observed_at=1,
            ordered=True,
            covered=True,
        )
    with archive.write() as db:
        db.execute("DELETE FROM membership WHERE day=? AND segment='morning'", (morning.day,))
        db.execute("INSERT INTO membership VALUES(?,'morning',1,2)", (morning.day,))
        db.execute(
            "UPDATE feeds SET end_ms=?,cursor='retired' WHERE day=? AND segment='morning'",
            (evening.end_ms, morning.day),
        )
        db.execute("INSERT INTO observed_cursor VALUES(?,'morning',1,'retired')", (morning.day,))
    return morning, evening
