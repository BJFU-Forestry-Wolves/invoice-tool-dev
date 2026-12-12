from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field


CLASSIFICATION_VERSION = "classify-2"
MATCH_VERSION = "match-3"
EXTRACTION_VERSION = "standalone-3"
KINDS = {"order": "订单截图", "invoice": "发票", "mixed": "混合文档", "unknown": "未识别文件"}


@dataclass
class Document:
    file_id: str
    file_hash: str
    paths: list[str]
    kind: str = "unknown"
    detected: dict = field(default_factory=dict)
    overrides: dict = field(default_factory=dict)
    field_status: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    page_types: dict[str, str] = field(default_factory=dict)
    reviewed: bool = False
    active: bool = True
    excluded: bool = False
    history: list[dict] = field(default_factory=list)
    relocated_paths: list[str] = field(default_factory=list)
    source_recovery: dict = field(default_factory=dict)
    ocr_runtime: dict = field(default_factory=dict)

    @property
    def values(self) -> dict:
        values = {**self.detected, **self.overrides}
        if "field_sources" in values:
            values["field_sources"] = {**values["field_sources"],
                **{key: "manual" for key in self.overrides if key in values["field_sources"]}}
        if "payment_time" in self.overrides and "transaction_reference_time" not in self.overrides:
            values.update(transaction_reference_time=self.overrides["payment_time"], transaction_time_type="payment",
                          transaction_time_precision=self.overrides.get("time_precision"), time_match_method="manual")
        if "reference_selection_reason" in self.detected and ("transaction_reference_time" in self.overrides or "payment_time" in self.overrides):
            values.update(time_match_method="manual", time_source_label="人工指定",
                          reference_selection_reason="已采用人工指定的报销参考日期")
        if "items" in self.overrides and "normalized_items" not in self.overrides:
            from payment_info.item_dictionary import normalize_item
            values["normalized_items"] = [normalize_item(text)[0] for text in self.overrides["items"]]
        return values

    @property
    def effective_kind(self) -> str:
        return self.overrides.get("kind", self.kind)

    @property
    def signature(self) -> str:
        payload = [self.file_hash, self.effective_kind, self.values, self.excluded]
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class BusinessGroup:
    group_id: str
    file_ids: list[str]
    signatures: dict[str, str]
    confirmed: bool = True
    warnings: list[str] = field(default_factory=list)
    confirmation_method: str = "manual"
    association_version: str = ""
    association_evidence: list[str] = field(default_factory=list)
    association_mode: str = "strict"
    association_snapshot: dict = field(default_factory=dict)


@dataclass
class Suggestion:
    order_id: str
    invoice_id: str
    score: int
    reasons: list[str]
    warnings: list[str]
    state: str = "pending"


@dataclass
class Workspace:
    input_root: str
    output_root: str
    cache_path: str
    documents: list[Document] = field(default_factory=list)
    groups: list[BusinessGroup] = field(default_factory=list)
    rejected: list[list[str]] = field(default_factory=list)
    scan_issues: list[dict] = field(default_factory=list)
    fingerprint: str = ""
    versions: dict = field(default_factory=dict)
    revision: int = 0
    schema_version: int = 2
    export_settings: dict = field(default_factory=dict)
    business_metadata: dict = field(default_factory=dict)
    supplemental_fields: dict = field(default_factory=dict)
    association_history: list[dict] = field(default_factory=list)
    association_diagnostics: dict = field(default_factory=dict)
    association_summary: dict = field(default_factory=dict)
    association_settings: dict = field(default_factory=dict)

    def document(self, file_id: str) -> Document:
        return next(d for d in self.documents if d.file_id == file_id)

    def payload(self) -> dict:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict) -> "Workspace":
        if payload.get("schema_version") not in (1, 2):
            raise ValueError("不支持的复核工作区版本")
        value = dict(payload)
        if value["schema_version"] == 1:
            for document in value.get("documents", []):
                detected = document["detected"]
                detected.setdefault("transaction_reference_time", detected.get("payment_time"))
                detected.setdefault("transaction_time_type", "payment" if detected.get("payment_time") else None)
                detected.setdefault("transaction_time_precision", detected.get("time_precision"))
                if "items" not in document.get("overrides", {}):
                    document["reviewed"] = False
            for group in value.get("groups", []):
                group["confirmed"] = False
                group.setdefault("warnings", []).append("时间与商品字段已升级，请重新核验")
            value["schema_version"] = 2
        value["documents"] = [Document(**d) for d in value.get("documents", [])]
        value["groups"] = [BusinessGroup(**g) for g in value.get("groups", [])]
        return cls(**value)
