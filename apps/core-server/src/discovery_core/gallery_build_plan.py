"""Bounded model of a user-selected gallery build, separate from automatic capture."""

import math
from datetime import date, datetime
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict

from .archive import ALL_RATINGS, CHICAGO, MAX_PAGE, Window
from .archive_gallery import Segment

Coverage = Literal["safe", "mature", "all"]
RATINGS: dict[Coverage, tuple[int, ...]] = {
    "safe": ALL_RATINGS[:2],
    "mature": ALL_RATINGS[:3],
    "all": ALL_RATINGS,
}
REFERENCE_RECORDS: dict[Coverage, int] = {"safe": 27_136, "mature": 39_712, "all": 82_050}


class BuildSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    day: date
    segment: Segment
    coverage: Coverage

    def windows(self, now: datetime) -> tuple[Window, ...]:
        if now.tzinfo is None or not date(2000, 1, 1) <= self.day < now.astimezone(CHICAGO).date():
            raise ValueError("Choose a finished Chicago calendar day.")
        if self.segment == "all":
            return (Window.on(self.day, "morning"), Window.on(self.day, "evening"))
        return (Window.on(self.day, self.segment),)

    @property
    def ratings(self) -> tuple[int, ...]:
        return RATINGS[self.coverage]


class BuildCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    action: Literal["start", "stop", "rebuild", "continue"]
    confirmation: date | None = None


class Estimate(TypedDict):
    benchmarkRecords: int
    listingRequests: int
    lowSeconds: int
    highSeconds: int


def estimate(selection: BuildSelection, unfinished_halves: int) -> Estimate:
    """A planning range, not a promise that the provider can still reach the date."""
    if not 0 <= unfinished_halves <= (2 if selection.segment == "all" else 1):
        raise ValueError("Invalid number of unfinished gallery periods.")
    # Preserve the reference corpus scale, adjusted to the v4 supported listing page size.
    # The reference clean and delayed cycles inform a range, not a live bandwidth probe.
    records = math.ceil(REFERENCE_RECORDS[selection.coverage] * unfinished_halves / 2)
    requests = math.ceil(records / MAX_PAGE)
    return {
        "benchmarkRecords": records,
        "listingRequests": requests,
        "lowSeconds": requests * 5,
        "highSeconds": math.ceil(
            (requests + 17 * len(selection.ratings) * unfinished_halves) * 7.32
        ),
    }
