"""Offline use case. The host owns paths and engine lifetime."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from .contracts import (API_VERSION, ExportPlan, FieldValue, InvoiceRecord, RecognitionRequest,
                        ReviewPatch, SourceDocument)
from .errors import CoreError
from .files import sha256_path
from .extraction import problems
from .models import Document, Workspace, SequenceEntry
from .reports import business_rows, validate_settings, write_business_workbook, DEFAULT_COLUMNS
from .review import apply_patch
from .storage import MemoryStore, RecordStore


def write_report(plan: ExportPlan, items):
    ws = Workspace("", str(plan.destination), "")
    entries = []
    for index, (key, item) in enumerate(zip(plan.document_ids, items, strict=True), 1):
        fields = item["fields"]
        values = dict(invoice_number=fields["number"], invoice_date=fields["date"],
                      invoice_type=fields["type"], invoice_amount=fields["amount"] or None)
        ws.documents.append(Document(key, item["digest"], [], "invoice", values, reviewed=True))
        ws.business_metadata[key] = {k: fields[k] for k in ("uploader", "purpose")}
        entries.append(SequenceEntry(str(index), key, [key], ""))
    ws.export_settings = validate_settings({"columns": [*DEFAULT_COLUMNS, "发票价税合计", "完整发票号码"]})
    rows = business_rows(ws, entries)
    for row, item in zip(rows, items, strict=True):
        row["values"].update({"日期": item["fields"]["paid_date"], "实付款": item["fields"]["paid"]})
    write_business_workbook(ws, plan.destination / "report.xlsx", rows, ws.export_settings)


def run_batch(source, destination, engine, context, *, edits=None, task_id=None, force_ocr=False,
              store: RecordStore | None = None):
    root, output = Path(source).resolve(), Path(destination).absolute()
    if not root.is_dir() or output.is_symlink() or output.resolve().is_relative_to(root):
        raise CoreError("DESTINATION", "Use separate input and output directories")
    paths = sorted(p for p in root.iterdir() if p.suffix.lower() in
                   {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"})
    if not paths or any(p.is_symlink() or not p.is_file() for p in paths):
        raise CoreError("INVALID", "Expected local invoices")
    if edits is None:
        edits = {}
    if not isinstance(edits, dict) or edits.keys() - {p.name for p in paths}:
        raise CoreError("INVALID", "Unknown edit target")
    inputs = list(paths)
    engine_id = engine.capabilities().id
    if engine_id == "fixture":
        inputs.extend(p.with_suffix(".json") for p in paths)
    if any(p.is_symlink() for p in inputs):
        raise CoreError("INVALID", "Unsupported input link")
    hashes = {p.name: sha256_path(p) for p in inputs}
    identity = [API_VERSION, engine_id, getattr(engine, "device", "cpu"),
                getattr(engine, "fingerprint", None), force_ocr, hashes, edits]
    fingerprint = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    if output.exists():
        if task_id and (output / "result.json").is_file() and (output / "report.xlsx").is_file():
            old = json.loads((output / "result.json").read_text("utf8"))
            if (old.get("task_id") == task_id and old.get("fingerprint") == fingerprint
                    and old.get("report_hash") == sha256_path(output / "report.xlsx")):
                return old
        raise CoreError("CONFLICT", "Existing output does not match this task")
    items = []
    if store is None:
        store = MemoryStore()
    with store.transaction():
        for n, path in enumerate(paths, 1):
            context.report("recognition", n, len(paths))
            digest = hashes[path.name]
            result = engine.recognize(RecognitionRequest(path, digest, force_ocr), context)
            doc = SourceDocument(path.name, path.name, digest)
            record = InvoiceRecord(doc, {k: FieldValue(v, evidence=tuple(result.candidates.get(k, ())))
                                         for k, v in result.fields.items()}, 1)
            try:
                prior = store.get(doc.id)
            except CoreError as exc:
                if exc.code != "NOT_FOUND":
                    raise
                prior = None
            if prior:
                if prior.source.digest != doc.digest:
                    raise CoreError("SOURCE_CHANGED", "A different document has the same name")
                record = InvoiceRecord(doc, {
                    k: FieldValue(v.detected, prior.fields[k].override if k in prior.fields else None, v.evidence)
                    for k, v in record.fields.items()
                }, prior.revision + 1)
            store.save(record, record.revision - 1)
            if path.name in edits:
                record = apply_patch(store.get(doc.id), ReviewPatch(record.revision, edits[path.name]))
                store.save(record, record.revision - 1)
            values = {k: v.value for k, v in record.fields.items()}
            issues = result.issues
            if record.revision > 1:
                previous = {*problems(result.fields), "请补充用途"}
                current = problems(values)
                if not values["purpose"]:
                    current.append("请补充用途")
                issues = list(dict.fromkeys(current + [text for text in issues if text not in previous]))
            items.append(dict(name=path.name, digest=digest, engine=result.engine, device=result.device,
                              fallback_reason=result.fallback_reason, method=result.method,
                              pages=result.pages, issues=issues, revision=record.revision,
                              fields=values,
                              overrides={k: v.override for k, v in record.fields.items() if v.override is not None}))
        context.report("export", 0, 1)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            stage = Path(temp) / "batch"
            stage.mkdir()
            write_report(ExportPlan(stage, tuple(p.name for p in paths)), items)
            data = dict(version=API_VERSION, task_id=task_id, fingerprint=fingerprint, items=items,
                        report_hash=sha256_path(stage / "report.xlsx"))
            (stage / "result.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
            if any(p.is_symlink() or sha256_path(p) != hashes[p.name] for p in inputs):
                raise CoreError("SOURCE_CHANGED", "Source changed during processing")
            context.checkpoint()
            if output.exists() or output.is_symlink():
                raise CoreError("CONFLICT", "Output appeared during processing")
            stage.rename(output)
    return data
