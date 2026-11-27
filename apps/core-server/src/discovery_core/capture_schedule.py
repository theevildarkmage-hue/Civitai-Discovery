"""Stable spread and Chicago wall-clock scheduling for authorized archive capture."""

import math
import secrets
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Literal

from .archive import CHICAGO
from .state import atomic_write

Interval = Literal[12, 24]


def stored_seed(path: Path) -> int:
    """Keep the installation's spread fixed without using an account or device identifier."""
    if path.is_symlink():
        raise ValueError("Invalid capture schedule path.")
    try:
        with path.open("r", encoding="ascii") as source:
            text = source.read(14).strip()
        parsed = int(text)
        if not 0 <= parsed < 2**31:
            raise ValueError("Invalid capture schedule seed.")
        return parsed
    except FileNotFoundError:
        seed = secrets.randbelow(2**31)
        atomic_write(path, str(seed))
        return seed


def capture_slots(stamp: int, hours: Interval, minute: int | None, seed: int) -> tuple[int, int]:
    """Return the previous and next slot from one clock observation.

    Spread intervals follow the UTC timeline. An explicit minute follows Chicago
    wall time. A repeated minute runs once at its first occurrence, and a skipped
    minute is shifted forward by the clock change.
    """
    if hours not in (12, 24) or minute is not None and not 0 <= minute < 1440:
        raise ValueError("Invalid capture schedule.")
    if minute is None:
        period = hours * 3600
        offset = seed % period
        previous = stamp - ((stamp - offset) % period)
        return previous, previous + period
    today = datetime.fromtimestamp(stamp, UTC).astimezone(CHICAGO).date()
    minutes = {minute, (minute + 720) % 1440} if hours == 12 else {minute}
    slots = sorted(
        {
            math.floor(
                datetime.combine(
                    today + timedelta(days=day), time(value // 60, value % 60), CHICAGO
                ).timestamp()
            )
            for day in (-1, 0, 1)
            for value in minutes
        }
    )
    return max(value for value in slots if value <= stamp), min(
        value for value in slots if value > stamp
    )
