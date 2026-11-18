import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from standalone import exporter
from standalone.exporter import build_plan, execute_plan, export_reports
from standalone.review import confirm_documents, create_group, edit_document
from standalone.sequence import sequence_entries
from payment_info.review_issues import document_review_issues, describe_reason
from standalone.source_preview import anchors
from test_standalone import doc, ws


def confirm(ws, *docs):
    confirm_documents(ws, [d.file_id for d in docs])


def test_group_shared_sequence_and_multiple_orders_keep_values(ws):
    late = doc(ws, "late.png", "order", payment_time="2026-09-02", order_paid_amount="60.00")
    early = doc(ws, "early.png", "order", payment_time="2026-08-01", order_paid_amount="53.00")
    invoice = doc(ws, "invoice.pdf", "invoice")
    group = create_group(ws, [late.file_id, invoice.file_id, early.file_id])
    plan = build_plan(ws)
    assert len(plan.sequence) == 1
    assert plan.sequence[0].item_id == group.group_id
    assert {op.sequence for op in plan.operations} == {"0001"}
    assert all(Path(op.destination).name.startswith("0001_") for op in plan.operations)
    report = export_reports(ws)
    book = load_workbook(report)
    sheet = book["顺序清单"]
    assert "53.00" in sheet["H2"].value and "60.00" in sheet["H2"].value
    assert sheet["I2"].value == 113
    assert sheet["M2"].value == "未复制"
    assert sheet["N2"].hyperlink is None
    book.close()


def test_sort_dates_ties_and_invoice_date_does_not_replace_transaction(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", invoice_date="2020-01-01")
    late = doc(ws, "late.png", "order", payment_time="2026-09-02")
    a = doc(ws, "a.png", "order", payment_time="2026-08-01")
    b = doc(ws, "b.png", "order", payment_time="2026-08-01")
    pending = doc(ws, "pending.png", "order", payment_time="2020-01-01")
    confirm(ws, invoice, late, a, b)
    sequence = sequence_entries(ws)
    assert [e.item_id for e in sequence] == sorted([a.file_id, b.file_id]) + [late.file_id, invoice.file_id]
    assert pending.file_id not in [e.item_id for e in sequence]
    assert [e.sequence for e in sequence] == ["0001", "0002", "0003", "0004"]


def test_no_confirmation_means_no_formal_numbers_and_pending_copy(ws):
    doc(ws, "order.png", "order")
    doc(ws, "invoice.pdf", "invoice")
    plan = build_plan(ws)
    assert plan.sequence == []
    assert all(op.sequence is None and Path(op.destination).parts[0] in ("订单截图","发票") for op in plan.operations)
    report, operations = execute_plan(ws, plan)
    book = load_workbook(report)
    assert book["顺序清单"].max_row == 1
    assert book["待复核"].max_row == 3
    assert all(o["status"] == "COPIED" for o in operations)
    assert all(not d.reviewed for d in ws.documents)
    book.close()


def test_duplicate_invoice_does_not_get_second_formal_number(ws):
    a = doc(ws, "a.pdf", "invoice")
    b = doc(ws, "b.pdf", "invoice")
    confirm(ws, a, b)
    plan = build_plan(ws)
    assert len(plan.sequence) == 1
    numbered = [op for op in plan.operations if op.sequence]
    assert len(numbered) == 1
    assert all(op.destination.startswith("发票") for op in plan.operations)


def test_invalid_and_excluded_not_copied_or_numbered(ws):
    missing = doc(ws, "missing.pdf", "invoice")
    excluded = doc(ws, "excluded.png", "order")
    confirm(ws, missing, excluded)
    Path(missing.paths[0]).unlink()
    excluded.excluded = True
    plan = build_plan(ws)
    assert not plan.operations and not plan.sequence
    report = export_reports(ws)
    data = json.loads((report.parent / "识别结果.json").read_text(encoding="utf-8"))
    assert {row["reason"] for row in data["not_copied"]} == {"来源失效", "已排除"}


def test_copy_failure_preserves_sequence_and_has_no_false_hyperlink(ws, monkeypatch):
    first = doc(ws, "first.png", "order", payment_time="2026-01-01")
    second = doc(ws, "second.png", "order", payment_time="2026-02-01")
    confirm(ws, first, second)
    original = exporter.shutil.copyfileobj
    def copy(source, target, *args):
        if Path(source.name).name == "first.png":
            raise OSError("synthetic copy failure")
        return original(source, target, *args)
    monkeypatch.setattr(exporter.shutil, "copyfileobj", copy)
    plan = build_plan(ws)
    report, outcomes = execute_plan(ws, plan)
    book = load_workbook(report)
    s = book["顺序清单"]
    assert s["A2"].value == "0001" and s["A3"].value == "0002"
    assert "synthetic copy failure" in s["M2"].value
    assert s["N2"].hyperlink is None and s["N3"].hyperlink
    index = book["整理附件索引"]
    assert index["G2"].hyperlink is None
    assert index["G3"].hyperlink.target == (Path(plan.batch_dir) / outcomes[1]["destination"]).as_uri()
    assert outcomes[0]["sequence"] == "0001" and outcomes[1]["sequence"] == "0002"
    book.close()


def test_change_invalidates_preview_before_any_copy(ws):
    order = doc(ws, "order.png", "order")
    confirm(ws, order)
    plan = build_plan(ws)
    edit_document(ws, order.file_id, {"order_paid_amount": "120"})
    with pytest.raises(ValueError):
        execute_plan(ws, plan)
    assert not Path(plan.batch_dir).exists()


def test_invalidated_group_cannot_silently_become_standalone_entries(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    create_group(ws, [order.file_id, invoice.file_id])
    edit_document(ws, order.file_id, {"order_paid_amount":"120"})
    assert invoice.reviewed
    assert sequence_entries(ws) == []


def test_one_order_multiple_invoices_sum_only_invoices(ws):
    order = doc(ws, "order.png", "order", order_paid_amount="120.00")
    a = doc(ws, "a.pdf", "invoice", invoice_amount="50.00", invoice_number="11111111")
    b = doc(ws, "b.pdf", "invoice", invoice_amount="60.00", invoice_number="22222222")
    create_group(ws, [order.file_id, a.file_id, b.file_id])
    plan = build_plan(ws)
    assert len(plan.sequence) == 1
    invoice_names = [Path(op.destination).name for op in plan.operations if ws.document(op.file_id).kind == "invoice"]
    assert any(n.startswith("0001_发票_01_") for n in invoice_names)
    assert any(n.startswith("0001_发票_02_") for n in invoice_names)
    report = export_reports(ws)
    book = load_workbook(report)
    assert book["顺序清单"]["I2"].value == 110
    assert "120.00" in book["顺序清单"]["H2"].value
    book.close()


@pytest.mark.parametrize("reason,title", [
    ("实付款存在不同金额候选", "实付款存在多个金额"),
    ("标签未明确表示实际付款", "金额未明确表示已付款"),
    ("实付款OCR置信度不足", "实付款识别置信度不足"),
    ("商品行排序归属不明确", "商品行排序归属不明确"),
    ("PDF文本层与OCR商品名称冲突", "商品名称来源冲突"),
])
def test_concrete_issue_names(reason, title):
    issue = describe_reason(reason)
    assert issue.title == title and issue.action


def test_manual_correction_and_confirmation_preserve_original_difference(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", field_comparisons={"invoice_amount":{"pdf_text":["113"], "ocr":["118"]}})
    edit_document(ws, invoice.file_id, {"invoice_amount":"113"})
    issues = document_review_issues(invoice)
    assert issues[0].processing_status == "CORRECTED"
    assert "已人工修正" in issues[0].description
    points = anchors(invoice)
    assert "已人工修正" in points[0].status
    confirm(ws, invoice)
    invoice.overrides.clear()
    assert "已人工确认，原来源差异保留" in document_review_issues(invoice)[0].description


def test_single_source_is_not_a_problem_and_sort_repair_is_not_verification(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", item_rows=[dict(text="test", verification_status="SINGLE_SOURCE_AVAILABLE")])
    assert document_review_issues(invoice) == []
    invoice.detected["item_rows"][0].update(verification_status="SOURCE_CONFLICT", layout_repair={"status":"AUTO_REPAIRED"})
    assert document_review_issues(invoice)[0].code == "ITEM_SOURCE_CONFLICT"
