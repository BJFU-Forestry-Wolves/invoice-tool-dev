"""Fork a private workspace and its OCR cache for non-destructive local acceptance."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from order_date.hashing import sha256_path
from order_date.pipeline import fingerprint_without_loading_engine
from order_date.workflow import MODEL_MANIFEST
from standalone.exporter import export_reports
from standalone.review import save_workspace
from standalone.workflow import StandaloneOptions, run_standalone, validate_roots


NOISE = {"合", "计", "合计", "小计", "数量", "计计", "小合"}


def validate_batch(baseline_path: Path, output: Path) -> dict:
    original_hash = sha256_path(baseline_path)
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    root, output = validate_roots(Path(baseline["input_root"]), output)
    source_cache = Path(baseline["cache_path"])
    with sqlite3.connect(source_cache.as_uri() + "?mode=ro", uri=True) as source:
        fingerprint = fingerprint_without_loading_engine(MODEL_MANIFEST)
        missing = [d["file_id"] for d in baseline["documents"] if d.get("active", True) and source.execute(
            "SELECT 1 FROM ocr_jobs WHERE file_hash=? AND engine_fingerprint=?", (d["file_hash"], fingerprint)).fetchone() is None]
        if missing:
            raise ValueError(f"当前引擎指纹对应OCR缓存缺失 {len(missing)} 项，未重新运行OCR")
        output.mkdir(parents=True, exist_ok=False)
        cache = output / ".order_date_cache.sqlite3"
        with sqlite3.connect(cache) as destination:
            source.backup(destination)
    cloned = {**baseline, "output_root": str(output), "cache_path": str(cache)}
    (output / "复核工作区.json").write_text(json.dumps(cloned, ensure_ascii=False, indent=2), encoding="utf-8")
    workspace = run_standalone(StandaloneOptions(root, output, cache))
    before = {d["file_id"]: d for d in baseline["documents"]}
    checks = dict(payment_regressions=0, reference_missing=0, noise_items=0, invoice_empty=0,
                  unflagged_suspicious=0, recovered_purchase=0, recovered_empty_invoice=0)
    counts = Counter()
    for document in workspace.documents:
        if not document.active:
            continue
        old = before.get(document.file_id, {}).get("detected", {})
        new = document.detected
        if document.effective_kind == "order":
            counts["orders"] += 1
            counts["reference_found"] += bool(new.get("transaction_reference_time"))
            counts[str(new.get("transaction_time_type"))] += 1
            checks["reference_missing"] += not bool(new.get("transaction_reference_time"))
            if old.get("payment_time") and old["payment_time"] != new.get("payment_time"):
                checks["payment_regressions"] += 1
            if not old.get("payment_time") and new.get("transaction_time_type") == "purchase" and new.get("transaction_reference_time"):
                checks["recovered_purchase"] += 1
        if document.effective_kind == "invoice":
            counts["invoices"] += 1
            checks["invoice_empty"] += not bool(new.get("items"))
            if old.get("items") and all(s.replace(" ", "") in NOISE for s in old["items"]) and new.get("items"):
                checks["recovered_empty_invoice"] += 1
        checks["noise_items"] += sum(s.replace(" ", "") in NOISE for s in new.get("items", []))
        verification = new.get("item_verification", {}).get("status")
        counts[str(verification)] += 1
        if verification in ("SUSPICIOUS", "SOURCE_CONFLICT") and document.field_status.get("items") != "NEEDS_REVIEW":
            checks["unflagged_suspicious"] += 1
    report = export_reports(workspace)
    save_workspace(workspace)
    result = dict(counts=counts, checks=checks, report_path=str(report), workspace_path=str(output / "复核工作区.json"),
                  baseline_unchanged=sha256_path(baseline_path) == original_hash,
                  original_ocr_reused=True)
    result["passed"] = result["baseline_unchanged"] and not any(checks[k] for k in
        ("payment_regressions", "reference_missing", "noise_items", "invoice_empty", "unflagged_suspicious"))
    (output / "本批验收结果.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="复用原OCR缓存，在新目录验证交易时间和商品识别；不覆盖基线")
    parser.add_argument("--baseline", type=Path, required=True, help="原复核工作区JSON")
    parser.add_argument("--output-dir", type=Path, required=True, help="必须是尚不存在的新目录")
    args = parser.parse_args(argv)
    result = validate_batch(args.baseline.resolve(), args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
