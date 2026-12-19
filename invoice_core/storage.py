from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from typing import Protocol

from .contracts import InvoiceRecord
from .errors import CoreError


class RecordStore(Protocol):
    def get(self, key: str) -> InvoiceRecord: ...

    def save(self, record: InvoiceRecord, expected_revision: int) -> None: ...

    def transaction(self) -> AbstractContextManager[None]: ...


class MemoryStore:
    def __init__(self, records: Iterable[InvoiceRecord] = ()) -> None:
        self._records: dict[str, InvoiceRecord] = {
            record.source.id: deepcopy(record) for record in records
        }

    def get(self, key: str) -> InvoiceRecord:
        record = self._records.get(key)
        if record is None:
            raise CoreError("NOT_FOUND", f"Record {key!r} not found")
        return deepcopy(record)

    def save(self, record: InvoiceRecord, expected_revision: int) -> None:
        key = record.source.id
        current = self._records.get(key)
        current_revision = 0 if current is None else current.revision
        if expected_revision != current_revision:
            raise CoreError(
                "CONFLICT",
                f"Revision conflict for {key!r}: expected {expected_revision}, got {current_revision}",
            )
        if record.revision != expected_revision + 1:
            raise CoreError(
                "CONFLICT",
                f"Next revision for {key!r} must be {expected_revision + 1}, got {record.revision}",
            )
        self._records[key] = deepcopy(record)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        snapshot = deepcopy(self._records)
        try:
            yield
        except BaseException:
            self._records = snapshot
            raise
