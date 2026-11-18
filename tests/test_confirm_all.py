import copy
from pathlib import Path

from openpyxl import load_workbook

from payment_info.review_issues import document_review_issues
from standalone.business_export import export_business_report
from standalone.models import BusinessGroup
from standalone.review import confirm_all_documents, create_group, load_workspace, save_workspace
from standalone.sequence import sequence_entries
from test_standalone import doc, ws


def test_confirm_all_preserves_fields_issues_and_rejected_suggestions(ws):
    order = doc(ws, "order.png", "order", order_paid_amount=None, payment_time=None)
    invoice = doc(ws, "invoice.pdf", "invoice", invoice_amount=None)
    order.overrides = {"items": ["人工名称"]}
    invoice.warnings = ["PDF文本与OCR商品名称不同"]
    ws.rejected = [[order.file_id, invoice.file_id]]
    before = [(copy.deepcopy(d.detected), copy.deepcopy(d.overrides), dict(d.field_status), list(d.warnings)) for d in ws.documents]
    events = []
    result = confirm_all_documents(ws, events.append)
    assert result == dict(confirmed=2, already_confirmed=0, skipped=[])
    assert all(d.reviewed for d in ws.documents)
    assert before == [(d.detected, d.overrides, d.field_status, d.warnings) for d in ws.documents]
    assert not ws.groups and ws.rejected == [[order.file_id, invoice.file_id]]
    assert order.values["order_paid_amount"] is None and invoice.values["invoice_amount"] is None
    assert any(issue.processing_status == "CONFIRMED" and "原来源差异保留" in issue.description
               for issue in document_review_issues(invoice))
    assert events[-1]["stage"] == "confirm_all" and events[-1]["current"] == 2
    revision = ws.revision
    assert confirm_all_documents(ws) == dict(confirmed=0, already_confirmed=2, skipped=[])
    assert ws.revision == revision
    path = save_workspace(ws)
    assert all(d.reviewed for d in load_workspace(path).documents)


def test_confirm_all_skips_invalid_excluded_unknown_conflict_and_failed(ws):
    valid = doc(ws, "valid.png", "order")
    missing = doc(ws, "missing.png", "order")
    Path(missing.paths[0]).unlink()
    excluded = doc(ws, "excluded.png", "order")
    excluded.excluded = True
    doc(ws, "unknown.png", "unknown")
    doc(ws, "mixed.pdf", "mixed")
    doc(ws, "a.pdf", "invoice", invoice_amount="1")
    doc(ws, "b.pdf", "invoice", invoice_amount="2")
    failed = doc(ws, "failed.pdf", "invoice", invoice_number="different-number")
    failed.field_status["ocr"] = "OCR_FAILED"
    result = confirm_all_documents(ws)
    assert result["confirmed"] == 1 and valid.reviewed
    assert len(result["skipped"]) == 7
    reasons = {reason for item in result["skipped"] for reason in item["reasons"]}
    assert reasons == {"来源失效，需要重新扫描", "已人工排除", "混合文档或文档类型未确定", "同号发票金额或内容冲突", "OCR 识别失败"}
    assert all(not d.reviewed for d in ws.documents if d != valid)
    assert all(item["source_files"] and item["file_id"] for item in result["skipped"])


def test_confirm_all_preserves_groups_and_never_restores_invalid_group(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    create_group(ws, [order.file_id, invoice.file_id])
    other = doc(ws, "other.png", "order")
    old = BusinessGroup("old", [other.file_id], {other.file_id: other.signature}, confirmed=False, warnings=["原确认失效"])
    ws.groups.append(old)
    groups = copy.deepcopy(ws.payload()["groups"])
    result = confirm_all_documents(ws)
    assert result["confirmed"] == 1 and result["already_confirmed"] == 2
    assert ws.payload()["groups"] == groups
    assert len(sequence_entries(ws)) == 1
    assert other.reviewed and not old.confirmed


def test_confirm_all_empty_workspace_finishes(ws):
    events = []
    assert confirm_all_documents(ws, events.append) == dict(confirmed=0, already_confirmed=0, skipped=[])
    assert ws.revision == 0
    assert events[-1]["stage"] == "confirm_all" and events[-1]["total"] == 0


def test_confirm_all_export_singles_and_duplicate_invoice_only_once(ws):
    doc(ws, "order.png", "order", payment_time=None, order_paid_amount=None)
    doc(ws, "a.pdf", "invoice")
    doc(ws, "b.pdf", "invoice")
    assert not sequence_entries(ws)
    result = confirm_all_documents(ws)
    assert result["confirmed"] == 3
    entries = sequence_entries(ws)
    assert len(entries) == 2
    assert sum(ws.document(fid).effective_kind == "invoice" for entry in entries for fid in entry.file_ids) == 1
    report = export_business_report(ws)
    with_book = load_workbook(report)
    try:
        assert with_book.active.max_row == 3
        assert [cell.value for cell in with_book.active[1]] == ["上传人", "日期", "开票日期", "发票类型", "实付款", "用途（必填）", "发票单号后四位"]
        assert all(with_book.active.cell(row, 5).value is None for row in (2, 3))
    finally:
        with_book.close()
