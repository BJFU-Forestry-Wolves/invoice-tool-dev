from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from order_date.cache_db import OCRCache
from order_date.input_loader import load_expense_records
from order_date.pipeline import build_engine, fingerprint_without_loading_engine, process_sources, scan_inputs
from order_date.workflow import MODEL_MANIFEST, _outside_repository

from .aggregator import aggregate_payments
from .cache import PaymentRuleCache
from .excel_report import write_report
from .extractor import extract_invoice, extract_payment_time
from .models import PaymentFileResult, RULE_VERSION, to_payload
from .item_dictionary import resource_fingerprint
from .order_cards import CARD_RULE_VERSION
from .pdf_layout import LAYOUT_VERSION
from .review_issues import describe_reason, issues_payload


@dataclass(frozen=True)
class WorkflowOptions:
    csv_path: Path
    attach_root: Path
    output_dir: Path
    cache_path: Path | None = None
    models_dir: Path | None = None
    cpu_threads: int = max(1, min(4, os.cpu_count() or 1))
    force_reprocess: bool = False


@dataclass(frozen=True)
class WorkflowResult:
    report_path: Path
    result_json_path: Path
    total_files: int
    accepted: int
    review: int
    failed: int


def run_payment_workflow(options: WorkflowOptions, progress_callback=None) -> WorkflowResult:
    output = _outside_repository(options.output_dir, "输出目录")
    # Same raw OCR cache as the existing order-date task; payment rule rows are namespaced.
    cache_path = _outside_repository(options.cache_path or output / ".order_date_cache.sqlite3", "缓存文件")
    records = load_expense_records(options.csv_path)
    bx_ids = {r.bx_id.upper() for r in records}
    issues, sources, kinds = [], [], []

    def emit(stage, current=0, total=0, current_file="", **kwargs):
        if progress_callback:
            progress_callback(dict(stage=stage, current=current, total=total, current_file=current_file, **kwargs))

    emit("scan")
    for directory, kind in (("订单截图", "order"), ("发票", "invoice")):
        folder = options.attach_root / directory
        if not folder.is_dir():
            issues.append({"source_file": directory, "code": "MISSING_DIRECTORY", "message": f"缺少{directory}目录"})
            continue
        scan = scan_inputs(folder, bx_ids=bx_ids)
        sources.extend(replace(s, relative_path=f"{directory}/{s.relative_path}") for s in scan.files)
        kinds.extend([kind] * len(scan.files))
        issues.extend({"source_file": f"{directory}/{i.relative_path}", "code": i.code, "message": i.message} for i in scan.issues)
    fingerprint = fingerprint_without_loading_engine(MODEL_MANIFEST)
    models_dir = options.models_dir or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "InvoiceAttachmentTool" / "models"
    results = []
    rule_hits = 0
    rule_version = RULE_VERSION + ":" + resource_fingerprint() + ":" + LAYOUT_VERSION + ":" + CARD_RULE_VERSION
    with OCRCache(cache_path) as cache:
        rules = PaymentRuleCache(cache)
        needs_engine = any(options.force_reprocess or cache.get(s.file_hash, fingerprint) is None for s in sources)
        engine = build_engine(models_dir, MODEL_MANIFEST, max(1, options.cpu_threads)) if needs_engine else None
        unique_sources = tuple({s.file_hash: s for s in sources}.values())
        unique_processing = process_sources(unique_sources, cache, fingerprint, engine, force=options.force_reprocess,
                                            on_progress=lambda current, total, result: emit("ocr", current, total, result.source.relative_path))
        by_hash = {r.source.file_hash: r for r in unique_processing}
        processing = tuple(replace(by_hash[s.file_hash], source=s) for s in sources)
        for current, (processed, kind) in enumerate(zip(processing, kinds), 1):
            source = processed.source
            artifact_fingerprint = cache.artifact_fingerprint(source.file_hash, fingerprint)
            if processed.status == "OCR_FAILED" or processed.cached_status == "OCR_FAILED":
                result = PaymentFileResult(source.bx_id, source.relative_path, source.file_hash, kind,
                                           field_status={key: "OCR_FAILED" for key in
                                                         (("payment_time",) if kind == "order" else ("invoice_amount", "items"))},
                                           review_reasons=(processed.error_message or "OCR识别失败",),
                                           status="OCR_FAILED", error_code=processed.error_code or "OCR_PREDICT_FAILED")
                if kind == "invoice":
                    from .pdf_text import read_pdf_text
                    native = read_pdf_text(source.path)
                    if any(page.blocks for page in native):
                        result = extract_invoice(source, (), native_pages=native)
                        result = replace(result, status="NEEDS_REVIEW", rule_version=rule_version,
                                         field_status={**result.field_status, "ocr": "OCR_FAILED"},
                                         review_reasons=(*result.review_reasons, "OCR辅助核验失败，保留PDF文本层结果，请核对原件"))
            else:
                cached = None if options.force_reprocess else rules.get(source.file_hash, kind, artifact_fingerprint, rule_version)
                if cached:
                    rule_hits += 1
                    result = replace(cached, bx_id=source.bx_id, source_file=source.relative_path)
                else:
                    result = (extract_payment_time if kind == "order" else extract_invoice)(source, processed.pages)
                    result = replace(result, rule_version=rule_version)
                    rules.store(result, artifact_fingerprint)
            comparison = processed.ocr_comparison or (processed.runtime or {}).get("comparison", {})
            result = replace(result, ocr_runtime=dict(processed.runtime or {}, comparison=comparison))
            if comparison.get("text_changed") or comparison.get("coordinates_changed"):
                result = replace(result, status="NEEDS_REVIEW",
                                 field_status={**result.field_status, "ocr_comparison": "NEEDS_REVIEW"},
                                 review_reasons=(*result.review_reasons, "CPU/GPU 或前后 OCR 文本、坐标存在差异，请对照原件"))
            results.append(result)
            emit("rules", current, len(processing), source.relative_path)
    summaries = aggregate_payments([r.bx_id for r in records], tuple(results))
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / f"支付信息识别结果_{timestamp}.json"
    payload = {"schema_version": 2, "rule_version": rule_version, "engine_fingerprint": fingerprint,
               "amount_source": "发票价税合计", "files": [to_payload(r) for r in results],
               "summaries": [to_payload(r) for r in summaries], "scan_issues": issues,
               "stats": {"rule_cache_hits": rule_hits, "ocr_cache_hits": sum(r.cache_hit for r in processing)},
               "review_issues": {r.source_file: issues_payload([describe_reason(reason) for reason in r.review_reasons]) for r in results}}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    emit("excel", 0, 1)
    report = write_report(output / f"支付信息识别结果_{timestamp}.xlsx", records, tuple(results), summaries, issues,
                          source_root=options.attach_root.resolve())
    accepted = sum(s.status == "AUTO_ACCEPTED" for s in summaries)
    failed = sum(r.status == "OCR_FAILED" for r in results)
    emit("excel", 1, 1, report.name, accepted=accepted, review=len(summaries) - accepted, failed=failed)
    return WorkflowResult(report, json_path, len(results), accepted, len(summaries) - accepted, failed)
