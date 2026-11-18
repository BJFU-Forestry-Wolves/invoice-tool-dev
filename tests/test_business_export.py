import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from standalone.auto_link import auto_link
from standalone.business_export import (DEFAULT_COLUMNS, business_rows, export_business_report,
    supplement_invoice_types, validate_settings)
from standalone.exporter import build_plan, execute_plan
from standalone.models import Workspace
from standalone.review import (confirm_documents, create_group, edit_document, group_summary,
    load_workspace, save_workspace, unlink_groups, verify_sources)
from standalone.sequence import sequence_entries
from test_standalone import doc, ws, fake_ocr
from test_payment_info import block
from order_date.models import OCRPage


def test_auto_order_number_does_not_confirm_fields(ws):
    order = doc(ws, "order.png", "order", order_numbers=["1234567890"])
    invoice = doc(ws, "invoice.pdf", "invoice", order_numbers=["1234567890"])
    order.warnings = ["商品名称核验：存在疑点"]
    before = [(d.reviewed, dict(d.field_status), list(d.warnings)) for d in ws.documents]
    ids = auto_link(ws)
    assert len(ids) == 1 and ws.groups[-1].confirmation_method == "automatic"
    assert before == [(d.reviewed, d.field_status, d.warnings) for d in ws.documents]
    assert group_summary(ws, ws.groups[-1])["confirmed"]
    assert len(sequence_entries(ws)) == 1
    assert auto_link(ws) == []


def test_auto_one_order_multiple_invoices_requires_full_sum(ws):
    ws.association_settings["mode"] = "strict"
    order = doc(ws, "order.png", "order", order_numbers=["1234567890"])
    a = doc(ws, "a.pdf", "invoice", invoice_number="11111111", invoice_amount="50.00", order_numbers=["1234567890"])
    b = doc(ws, "b.pdf", "invoice", invoice_number="22222222", invoice_amount="63.00", order_numbers=["1234567890"])
    assert len(auto_link(ws)) == 1
    assert group_summary(ws, ws.groups[-1])["payment_amount"] == "113.00"


@pytest.mark.parametrize("case", ["amount_mismatch", "amount_missing", "rejected", "different_number", "model_conflict", "untrusted_amount"])
def test_auto_rejects_unsafe_pairs(ws, case):
    ws.association_settings["mode"] = "strict"
    order = doc(ws, "order.png", "order", order_numbers=["1234567890"])
    invoice = doc(ws, "invoice.pdf", "invoice", order_numbers=["1234567890"])
    if case == "amount_mismatch": invoice.detected["invoice_amount"] = "112.00"
    if case == "amount_missing": invoice.detected["invoice_amount"] = None
    if case == "rejected": ws.rejected.append([order.file_id, invoice.file_id])
    if case == "different_number": invoice.detected["order_numbers"] = ["9999999999"]
    if case == "model_conflict":
        order.detected["item_rows"] = [{"spec":"DEMO-20"}]
        invoice.detected["item_rows"] = [{"spec":"DEMO-30"}]
    if case == "untrusted_amount": invoice.field_status["invoice_amount"] = "NEEDS_REVIEW"
    assert auto_link(ws) == []


def test_auto_uniqueness_checks_all_candidates_not_top_three(ws):
    for i in range(5):
        doc(ws, f"order{i}.png", "order")
        doc(ws, f"invoice{i}.pdf", "invoice", invoice_number=str(12345670+i))
    assert auto_link(ws) == []


def test_amount_name_requires_both_sides_unique(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    assert len(auto_link(ws)) == 1
    assert "已核实金额一致" in ws.groups[-1].association_evidence


def test_rejecting_same_number_invoice_covers_duplicate_encodings(ws):
    order=doc(ws,"order.png","order")
    a=doc(ws,"a.pdf","invoice")
    b=doc(ws,"b.pdf","invoice")
    noncanonical=max((a,b),key=lambda d:d.file_id)
    ws.rejected.append([order.file_id,noncanonical.file_id])
    assert auto_link(ws)==[]


def test_auto_preserves_manual_groups_and_unlink_does_not_recreate(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    manual = create_group(ws, [order.file_id, invoice.file_id])
    assert auto_link(ws) == [] and manual.confirmation_method == "manual"
    unlink_groups(ws, [order.file_id])
    assert len(auto_link(ws)) == 1
    unlink_groups(ws, [order.file_id])
    assert auto_link(ws) == []


def test_field_change_invalidates_only_related_auto_group(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    auto_link(ws)
    edit_document(ws, order.file_id, {"order_paid_amount":"120"})
    assert not ws.groups[-1].confirmed
    assert sequence_entries(ws) == []
    assert auto_link(ws) == []


def test_auto_rule_update_invalidates_association_not_human_fields(ws,monkeypatch):
    ws.association_settings["mode"] = "strict"
    import standalone.auto_link as module
    order=doc(ws,"order.png","order")
    doc(ws,"invoice.pdf","invoice")
    confirm_documents(ws,[order.file_id])
    auto_link(ws)
    monkeypatch.setattr(module,"AUTO_LINK_VERSION","changed-auto-rule")
    verify_sources(ws)
    assert not ws.groups[-1].confirmed and order.reviewed


def test_supplemental_metadata_and_auto_groups_survive_cached_rescan(fake_ocr,monkeypatch):
    from standalone import workflow
    from standalone.workflow import run_standalone
    options,calls=fake_ocr
    (options.input_dir/"order.png").write_bytes(b"order")
    (options.input_dir/"invoice.pdf").write_bytes(b"invoice")
    workspace=run_standalone(options)
    assert len(workspace.groups)==1
    assert auto_link(workspace)==[]
    workspace.export_settings={"uploader":"某某"}
    workspace.business_metadata={"example":{"purpose":"保留"}}
    save_workspace(workspace)
    monkeypatch.setattr(workflow,"build_engine",lambda *_:pytest.fail("must not rerun OCR"))
    restored=run_standalone(options)
    assert restored.export_settings==workspace.export_settings
    assert restored.business_metadata==workspace.business_metadata
    assert all(g.confirmed for g in restored.groups if g.confirmation_method=="automatic")
    assert len(calls)==2


def test_clean_default_report_exact_headers_no_audit_columns_and_zero(ws):
    order = doc(ws, "order.png", "order", order_paid_amount="0.00")
    invoice = doc(ws, "invoice.pdf", "invoice", invoice_amount="0.00", invoice_number="12340001")
    auto_link(ws)
    ws.export_settings = {"uploader":"测试人员"}
    ws.supplemental_fields[invoice.file_id] = {"invoice_type":"电子普通发票"}
    report = export_business_report(ws)
    book = load_workbook(report)
    assert book.sheetnames == ["报销顺序表"]
    sheet = book.active
    assert [c.value for c in sheet[1]] == DEFAULT_COLUMNS
    assert sheet["A2"].value == "测试人员"
    assert sheet["E2"].value == 0
    assert sheet["F2"].value == "打印纸"
    assert sheet["G2"].value == "0001" and sheet["G2"].data_type == "s"
    assert sheet.max_column == 7
    book.close()


def test_clean_multiple_invoices_alignment_and_manual_purpose(ws):
    ws.association_settings["mode"] = "strict"
    order = doc(ws, "order.png", "order", order_numbers=["1234567890"])
    a = doc(ws, "a.pdf", "invoice", invoice_number="22220002", invoice_amount="50", invoice_date="2026-08-19", order_numbers=["1234567890"])
    b = doc(ws, "b.pdf", "invoice", invoice_number="11110001", invoice_amount="63", invoice_date="2026-08-17", order_numbers=["1234567890"])
    group_id = auto_link(ws)[0]
    ws.business_metadata[group_id] = {"uploader":"某某", "purpose":"手工用途"}
    ws.supplemental_fields[a.file_id] = {"invoice_type":"普通发票"}
    ws.supplemental_fields[b.file_id] = {"invoice_type":"专用发票"}
    row = business_rows(ws)[0]["values"]
    assert row["开票日期"] == "2026-08-17\n2026-08-19"
    assert row["发票单号后四位"] == "0001\n0002"
    assert row["发票类型"] == "专用发票\n普通发票"
    assert row["实付款"] == Decimal("113")
    assert row["用途（必填）"] == "手工用途"


def test_unknown_fields_stay_blank_and_empty_manual_purpose_allowed(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", invoice_number=None, invoice_date=None, items=[])
    confirm_documents(ws,[invoice.file_id])
    ws.business_metadata[invoice.file_id] = {"purpose":""}
    row = business_rows(ws)[0]["values"]
    assert row["日期"] == "" and row["实付款"] is None
    assert row["开票日期"] == "" and row["发票单号后四位"] == "" and row["用途（必填）"] == ""
    assert export_business_report(ws).is_file()


def test_column_choice_order_and_settings_restore(ws):
    order = doc(ws, "order.png", "order")
    confirm_documents(ws,[order.file_id])
    ws.export_settings = {"columns":["用途（必填）","序号","实付款"],"uploader":"某某"}
    path = save_workspace(ws)
    restored = load_workspace(path)
    assert restored.export_settings == ws.export_settings
    report = export_business_report(restored)
    book = load_workbook(report)
    assert [c.value for c in book.active[1]] == ws.export_settings["columns"]
    book.close()
    with pytest.raises(ValueError): validate_settings({"columns":["处理结果"]})


def test_supplemental_invoice_type_does_not_change_signatures_or_confirmation(ws,monkeypatch):
    from payment_info import pdf_text
    invoice = doc(ws, "invoice.pdf", "invoice")
    confirm_documents(ws,[invoice.file_id])
    before = invoice.signature
    monkeypatch.setattr(pdf_text,"read_pdf_text",lambda _: (OCRPage(0,(block("电子发票（普通发票）"),)),))
    supplement_invoice_types(ws)
    assert invoice.signature == before and invoice.reviewed
    assert ws.supplemental_fields[invoice.file_id]["invoice_type"] == "增值税电子普通发票"


def test_one_click_copies_all_files_but_report_only_determined(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    pending = doc(ws, "pending.png", "order", order_paid_amount="999.00")
    auto_link(ws)
    plan = build_plan(ws, unmatched_folder="未关联附件")
    report,outcomes = execute_plan(ws,plan,simple=True,detailed=False)
    assert len(outcomes)==3 and all(op["status"]=="COPIED" for op in outcomes)
    assert next(op for op in outcomes if op["file_id"]==pending.file_id)["destination"].startswith("订单截图")
    book=load_workbook(report)
    assert book.active.max_row==2
    assert not (report.parent/"独立识别报告.xlsx").exists()
    assert not order.reviewed and not invoice.reviewed
    book.close()


def test_cli_explicit_opt_in_simple_report(ws):
    import standalone_cli
    doc(ws,"order.png","order")
    doc(ws,"invoice.pdf","invoice")
    path=save_workspace(ws)
    assert standalone_cli.main(["--workspace",str(path),"--auto-associate","--simple-report","--organize","--uploader","某某"])==0
    report=next(Path(ws.output_root).glob("整理批次_*/报销顺序表.xlsx"))
    book=load_workbook(report)
    assert book.active["A2"].value=="某某"
    assert book.active.max_row==2
    book.close()
