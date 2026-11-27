"""Bounded, like-for-like archive volume verification for provider capture."""

import sqlite3
from datetime import date, timedelta
from statistics import median


def suspicious_count(
    db: sqlite3.Connection,
    peers: sqlite3.Connection,
    key: tuple[str, str, int],
) -> bool:
    """A severe recent gap is a retry signal, never proof that artwork is absent."""
    day, segment, rating = key
    earliest = (date.fromisoformat(day) - timedelta(days=14)).isoformat()
    history = peers.execute(
        """SELECT f.day,COUNT(b.image_id) FROM feeds f
        LEFT JOIN membership b ON b.day=f.day AND b.segment=f.segment AND b.rating=f.rating
        WHERE f.day>=? AND f.day<? AND f.segment=? AND f.rating=? AND f.status='complete'
          AND archive_canonical(f.day,f.segment,f.start_ms,f.end_ms)
        GROUP BY f.day""",
        (earliest, day, segment, rating),
    ).fetchall()
    if len(history) < 3:
        return False
    typical = median([int(row[1]) for row in history])
    if typical < 1000:
        return False
    count = int(
        db.execute(
            "SELECT COUNT(*) FROM membership WHERE day=? AND segment=? AND rating=?", key
        ).fetchone()[0]
    )
    return count < typical * 0.2
