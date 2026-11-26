"""Persistent receipts for the one bounded, read-only module job."""

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from pydantic import Field, RootModel, ValidationError

from .module_contracts import Spec
from .state import atomic_write


class Receipt(Spec):
    at: Annotated[int, Field(ge=0)]
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    count: Annotated[int, Field(ge=0, le=12)]
    revision: Annotated[int, Field(ge=0)]


class Receipts(RootModel[dict[str, Receipt]]):
    root: Annotated[dict[str, Receipt], Field(max_length=64)]


class JobLedger:
    def __init__(self, path: Path):
        self.path = path
        self.running = threading.Lock()

    def read(self) -> dict[str, Receipt]:
        if self.path.is_symlink():
            return {}
        try:
            with self.path.open("rb") as file:
                data = file.read(16_385)
            return Receipts.model_validate_json(data).root if len(data) <= 16_384 else {}
        except FileNotFoundError, ValidationError:
            return {}

    def save(self, rows: dict[str, Receipt]) -> None:
        atomic_write(self.path, Receipts(rows).model_dump_json())

    @staticmethod
    def measure(now: int, digest: str, revision: int, scan: Callable[[], int]) -> Receipt:
        return Receipt(at=now, digest=digest, count=scan(), revision=revision)
