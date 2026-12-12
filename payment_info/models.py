from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal


RULE_VERSION = "payment-2.4.1"
AMOUNT_SOURCE = "发票价税合计"


@dataclass(frozen=True)
class TimeCandidate:
    value: str
    precision: str
    page_index: int
    evidence: str
    confidence: float
    corrected: bool = False
    time_type: str = "payment"
    label: str = ""
    match_method: str = "exact"
    bbox: tuple | None = None
    label_bbox: tuple | None = None
    page_size: tuple | None = None
    coordinate_space: str | None = None
    rotation: int | None = None


@dataclass(frozen=True)
class PaymentFileResult:
    bx_id: str
    source_file: str
    file_hash: str
    kind: str
    payment_time: str | None = None
    time_precision: str | None = None
    time_candidates: tuple[TimeCandidate, ...] = ()
    order_numbers: tuple[str, ...] = ()
    invoice_number: str | None = None
    invoice_amount: Decimal | None = None
    items: tuple[str, ...] = ()
    field_status: dict[str, str] = field(default_factory=dict)
    evidence: tuple[str, ...] = ()
    review_reasons: tuple[str, ...] = ()
    status: str = "NEEDS_REVIEW"
    error_code: str | None = None
    rule_version: str = RULE_VERSION
    transaction_reference_time: str | None = None
    transaction_time_type: str | None = None
    transaction_time_precision: str | None = None
    time_source_label: str | None = None
    time_match_method: str | None = None
    normalized_items: tuple[str, ...] = ()
    item_rows: tuple[dict, ...] = ()
    item_verification: dict = field(default_factory=dict)
    field_sources: dict = field(default_factory=dict)
    field_comparisons: dict = field(default_factory=dict)
    order_paid_amount: Decimal | None = None
    order_paid_candidates: tuple[dict, ...] = ()
    ocr_runtime: dict = field(default_factory=dict)
    creation_time: str | None = None
    time_ambiguous: bool = False
    reference_selection_reason: str | None = None
    purchase_time: str | None = None
    order_regions: tuple[dict, ...] = ()


@dataclass(frozen=True)
class PaymentSummary:
    bx_id: str
    payment_time: str | None
    time_precision: str | None
    payment_amount: Decimal | None
    items: tuple[str, ...]
    time_candidates: tuple[str, ...]
    source_files: tuple[str, ...]
    review_reasons: tuple[str, ...]
    field_status: dict[str, str]
    status: str
    amount_source: str = AMOUNT_SOURCE
    transaction_reference_time: str | None = None
    transaction_time_type: str | None = None
    normalized_items: tuple[str, ...] = ()
    item_verification: dict = field(default_factory=dict)
    transaction_time_precision: str | None = None


def to_payload(result: PaymentFileResult | PaymentSummary) -> dict:
    payload = asdict(result)
    for key in ("invoice_amount", "payment_amount", "order_paid_amount"):
        if key in payload and payload[key] is not None:
            payload[key] = str(payload[key])
    return payload


def file_from_payload(payload: dict) -> PaymentFileResult:
    value = dict(payload)
    if value.get("invoice_amount") is not None:
        value["invoice_amount"] = Decimal(value["invoice_amount"])
    if value.get("order_paid_amount") is not None:
        value["order_paid_amount"] = Decimal(value["order_paid_amount"])
    value["order_paid_candidates"] = tuple(value.get("order_paid_candidates", ()))
    value["time_candidates"] = tuple(TimeCandidate(**item) for item in value.get("time_candidates", ()))
    for key in ("order_regions", "items", "order_numbers", "evidence", "review_reasons", "normalized_items", "item_rows"):
        value[key] = tuple(value.get(key, ()))
    return PaymentFileResult(**value)
