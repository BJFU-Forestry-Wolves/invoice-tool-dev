from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .tasks import TaskContext

API_VERSION = 1


@dataclass(frozen=True)
class EngineCapabilities:
    id: str
    available: bool
    devices: tuple[str, ...]
    reason: str = ""


@dataclass(frozen=True)
class RecognitionRequest:
    path: Path
    digest: str
    force_ocr: bool = False


@dataclass(frozen=True)
class RecognitionResult:
    fields: dict[str, Any]
    candidates: dict[str, Any]
    issues: list[Any]
    method: str
    pages: int
    engine: str
    device: str
    raw: str = ""
    fallback_reason: str = ""
    ocr_pages: tuple[Any, ...] = ()


class OCREngine(Protocol):
    def capabilities(self) -> EngineCapabilities: ...

    def recognize(
        self,
        request: RecognitionRequest,
        context: TaskContext,
    ) -> RecognitionResult: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class FieldValue:
    detected: str
    override: str | None = None
    evidence: tuple[Any, ...] = ()

    @property
    def value(self) -> str:
        return self.detected if self.override is None else self.override


@dataclass(frozen=True)
class ReviewPatch:
    expected_revision: int
    changes: dict[str, str]


@dataclass(frozen=True)
class BusinessGroup:
    id: str
    document_ids: tuple[str, ...]


@dataclass(frozen=True)
class ExportPlan:
    destination: Path
    document_ids: tuple[str, ...]


@dataclass(frozen=True)
class SourceDocument:
    id: str
    name: str
    digest: str


@dataclass(frozen=True)
class InvoiceRecord:
    source: SourceDocument
    fields: dict[str, FieldValue]
    revision: int
