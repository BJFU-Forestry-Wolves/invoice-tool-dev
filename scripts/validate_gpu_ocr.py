"""Private CPU/GPU benchmark and isolated acceptance. Never writes into the source workspace."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from order_date.cache_db import OCRCache, CachedOCR, _page_from_json, _page_to_json
from order_date.hashing import sha256_path
from order_date.models import SourceFile
from order_date.pipeline import build_engine, fingerprint_without_loading_engine, process_sources
from order_date.ocr_runtime import device_context
from order_date.workflow import MODEL_MANIFEST
from order_date.model_manager import default_models_dir
from standalone.extractor import classify_and_extract
from standalone.review import load_workspace, save_workspace
from standalone.exporter import export_reports
from standalone.workflow import StandaloneOptions, run_standalone, validate_roots
from task_progress import TaskProgress, progress_context


def source_for(document):
    path = next(Path(p) for p in document.paths if Path(p).is_file())
    stat = path.stat()
    return SourceFile("", path, path.name, document.file_hash, path.suffix.lower(), stat.st_size, stat.st_mtime_ns)


def benchmark(workspace, output, devices):
    fingerprint = fingerprint_without_loading_engine(MODEL_MANIFEST)
    with sqlite3.connect(Path(workspace.cache_path).as_uri()+"?mode=ro", uri=True) as connection:
        # Benchmark selection must not initialize/migrate the live cache.
        items = []
        for document in workspace.documents:
            if not document.active or document.excluded:
                continue
            rows = connection.execute("SELECT ocr_payload_json FROM ocr_results WHERE file_hash=? AND engine_fingerprint=? ORDER BY page_index",
                                      (document.file_hash, fingerprint)).fetchall()
            items.append((document, CachedOCR("OCR_SUCCEEDED", tuple(_page_from_json(row[0]) for row in rows), None, None)))
    orders = [(d, c) for d, c in items if d.effective_kind == "order" and c and c.pages]
    invoices = [(d, c) for d, c in items if d.effective_kind == "invoice" and c and c.pages]
    count = lambda pair: sum(len(p.blocks) for p in pair[1].pages)
    singles = [pair for pair in invoices if len(pair[1].pages) == 1]
    chosen = [("ordinary_order", min(orders, key=count)[0]), ("long_order", max(orders, key=count)[0]),
              ("single_invoice", min(singles, key=count)[0]),
              ("multi_invoice", max(invoices, key=lambda pair: len(pair[1].pages))[0])]
    results = {}
    memory, stop = [], threading.Event()
    def sample_memory():
        while not stop.is_set():
            try:
                row = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                               text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                memory.append(float(row.strip().splitlines()[0]))
            except Exception:
                pass
            stop.wait(.5)
    monitor = threading.Thread(target=sample_memory, daemon=True)
    monitor.start()
    try:
        for device in devices:
            events = []
            def display(event):
                events.append(event)
                if event["stage"] in ("model_init", "ocr_page", "ocr_fallback"):
                    print(json.dumps(event, ensure_ascii=False), flush=True)
            with device_context(device), progress_context(TaskProgress(display)), OCRCache(output / f"benchmark_{device.replace(':', '_')}.sqlite3") as cache:
                engine = build_engine(default_models_dir(), MODEL_MANIFEST, 4)
                for label, document in chosen:
                    source = source_for(document)
                    started = monotonic()
                    processed = process_sources((source,), cache, fingerprint, engine, force=True)[0]
                    elapsed = monotonic()-started
                    fields = classify_and_extract(source, processed.pages) if processed.pages else {}
                    record = dict(device=device, label=label, file=source.path.name, seconds=elapsed,
                                  status=processed.status, runtime=processed.runtime, fields=fields, error=processed.error_message)
                    results.setdefault(label, {})[device] = record
                    (output / f"{label}_{device.replace(':', '_')}_raw.json").write_text(
                        "["+",".join(_page_to_json(p) for p in processed.pages)+"]", encoding="utf-8")
                    print(json.dumps({k: v for k, v in record.items() if k != "fields"}, ensure_ascii=False), flush=True)
                results["initialization_"+device] = [e["initialization_seconds"] for e in events if "initialization_seconds" in e]
        for label, document in chosen:
            records = results[label]
            if "cpu" in records and "gpu:0" in records:
                fields = ("transaction_reference_time", "order_paid_amount", "invoice_amount", "invoice_number", "items")
                before, after = records["cpu"]["fields"].get("detected", {}), records["gpu:0"]["fields"].get("detected", {})
                results[label]["field_differences"] = {key: [before.get(key), after.get(key)] for key in fields if before.get(key) != after.get(key)}
                raw = {device: json.loads((output / f"{label}_{device.replace(':', '_')}_raw.json").read_text(encoding="utf-8")) for device in ("cpu", "gpu:0")}
                geometry = lambda pages: [[b["polygon"] for b in p["blocks"]] for p in pages]
                results[label]["coordinates_differ"] = geometry(raw["cpu"]) != geometry(raw["gpu:0"])
        results["peak_gpu_memory_mib"] = max(memory, default=None)
    finally:
        stop.set()
        monitor.join(timeout=3)
        (output / "benchmark.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return results


def full_acceptance(workspace_path, output):
    original_hash = sha256_path(workspace_path)
    workspace = load_workspace(workspace_path)
    target = output / "full_batch"
    _, target = validate_roots(Path(workspace.input_root), target)
    target.mkdir(exist_ok=False)
    cache_path = target / ".order_date_cache.sqlite3"
    with sqlite3.connect(Path(workspace.cache_path).as_uri()+"?mode=ro", uri=True) as source, sqlite3.connect(cache_path) as dest:
        source.backup(dest)
    workspace.output_root, workspace.cache_path = str(target), str(cache_path)
    save_workspace(workspace)
    events = []
    def display(event):
        events.append(event)
        if event["stage"] in ("ocr", "ocr_page", "rules", "associate", "ocr_fallback"):
            print(json.dumps(event, ensure_ascii=False), flush=True)
    started = monotonic()
    with device_context("gpu:0"), progress_context(TaskProgress(display)):
        result = run_standalone(StandaloneOptions(Path(workspace.input_root), target, cache_path, force_reprocess=True))
        report = export_reports(result)
    comparisons = []
    keys = ("transaction_reference_time", "order_paid_amount", "invoice_amount", "invoice_number", "items")
    for document in result.documents:
        previous = workspace.document(document.file_id)
        if document.overrides != previous.overrides:
            raise AssertionError("Manual overrides changed")
        differences = {key: [previous.detected.get(key), document.detected.get(key)] for key in keys
                       if previous.detected.get(key) != document.detected.get(key)}
        comparisons.append(dict(file_id=document.file_id, paths=document.paths, runtime=document.ocr_runtime,
                                differences=differences, reviewed=document.reviewed))
    if sha256_path(workspace_path) != original_hash:
        raise AssertionError("Source workspace was modified")
    summary = dict(seconds=monotonic()-started, files=len(result.documents),
                   failed=sum(d.field_status.get("ocr") == "OCR_FAILED" for d in result.documents),
                   gpu_files=sum(d.ocr_runtime.get("device") == "gpu:0" for d in result.documents),
                   changed_fields=sum(bool(d["differences"]) for d in comparisons),
                   manual_overrides_preserved=True, original_workspace_unchanged=True,
                   report=str(report), comparisons=comparisons)
    (output / "full_acceptance.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "comparisons"}, ensure_ascii=False), flush=True)


def cached_acceptance(workspace_path, output):
    """Resume the validated GPU cache in a fresh workspace; no inference is allowed."""
    workspace = load_workspace(workspace_path)
    output.mkdir(exist_ok=False)
    cache_path = output / ".order_date_cache.sqlite3"
    with sqlite3.connect(Path(workspace.cache_path).as_uri()+"?mode=ro", uri=True) as source, sqlite3.connect(cache_path) as target:
        source.backup(target)
    before = {d.file_id: (d.overrides.copy(), d.reviewed, d.signature) for d in workspace.documents}
    workspace.output_root, workspace.cache_path = str(output), str(cache_path)
    save_workspace(workspace)
    events = []
    with device_context("gpu:0"), progress_context(TaskProgress(events.append)):
        result = run_standalone(StandaloneOptions(Path(workspace.input_root), output, cache_path))
    stats = [event for event in events if "cache_hits" in event][-1]
    assert stats["cache_hits"] == len(workspace.documents) and stats["new_ocr"] == 0
    assert not any(event["stage"] == "model_init" for event in events)
    assert all(before[d.file_id] == (d.overrides, d.reviewed, d.signature) for d in result.documents)
    summary = dict(cache_hits=stats["cache_hits"], new_ocr=stats["new_ocr"], gpu_worker_started=False,
                   manual_values_and_review_preserved=True)
    (output / "cache_reuse_acceptance.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--devices", nargs="+", default=["gpu:0", "cpu"])
    parser.add_argument("--skip-benchmark", action="store_true")
    parser.add_argument("--skip-full", action="store_true")
    args = parser.parse_args()
    workspace = load_workspace(args.workspace)
    _, output = validate_roots(Path(workspace.input_root), args.output)
    output.mkdir(exist_ok=False)
    if not args.skip_benchmark:
        benchmark(workspace, output, args.devices)
    if not args.skip_full:
        full_acceptance(args.workspace, output)


if __name__ == "__main__":
    main()
