import json
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from order_date.hashing import sha256_path
from order_date.models import OCRPage
from standalone import exporter, workflow
from standalone.exporter import build_plan, execute_plan, export_reports, safe_component
from standalone.extractor import classify_and_extract
from standalone.models import Document, Workspace
from standalone.review import (confirm_documents, create_group, edit_document, group_summary, load_workspace,
                               reject_suggestion, save_workspace, set_excluded, suggestions, unlink_groups, verify_sources)
from standalone.workflow import StandaloneOptions, reclassify, run_standalone, scan_documents, validate_roots
from test_payment_info import block, invoice_page, order_page, source


def doc(workspace, name, kind, **values):
    path = Path(workspace.input_root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(name.encode())
    file_hash = sha256_path(path)
    data = dict(payment_time="2026-08-16T12:34:56" if kind == "order" else None,
                time_precision="second", invoice_amount="113.00" if kind == "invoice" else None,
                invoice_number="12345678" if kind == "invoice" else None, items=["打印纸"],
                order_numbers=[], order_paid_amount="113.00" if kind == "order" else None,
                merchant="DEMO商店" if kind == "order" else None, seller="DEMO商店" if kind == "invoice" else None,
                invoice_date="2026-08-17" if kind == "invoice" else None)
    data.update(values)
    document = Document("F-" + file_hash, file_hash, [str(path)], kind, data,
                        field_status={"order_paid_amount": "AUTO_ACCEPTED"} if kind == "order" else {"invoice_amount": "AUTO_ACCEPTED"})
    workspace.documents.append(document)
    return document


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    return Workspace(str(root), str(tmp_path / "output"), str(tmp_path / "cache.sqlite3"))


@pytest.fixture
def fake_ocr(tmp_path, monkeypatch):
    root = tmp_path / "input"
    root.mkdir()
    calls = []
    order = order_page()
    order = replace(order, blocks=order.blocks + (block("订单详情", y=0), block("实付款：￥113.00", y=110, width=250),
                                                  block("商家名称：DEMO商店", y=160, width=300),
                                                  block("商品名称：打印纸", y=210, width=300)))
    invoice = invoice_page()
    invoice = replace(invoice, blocks=invoice.blocks + (block("开票日期：2026-08-17", x=400, y=65, width=300),
                                                        block("销售方名称：DEMO商店", x=400, y=450, width=300)))

    class Engine:
        def predict(self, path):
            calls.append(path.name)
            if path.name.startswith("fail"):
                raise ValueError("synthetic OCR error")
            if path.name.startswith("mixed"):
                return (order, replace(invoice, page_index=1))
            if path.name.startswith("unknown"):
                return (OCRPage(0, (block("无关内容"),)),)
            return (order,) if path.name.startswith("order") or path.read_bytes() == b"one" else (invoice,)

    monkeypatch.setattr(workflow, "build_engine", lambda *_: Engine())
    monkeypatch.setattr(workflow, "fingerprint_without_loading_engine", lambda _: "fake")
    return StandaloneOptions(root, tmp_path / "output"), calls


def test_scan_arbitrary_names_nested_duplicates_and_unsupported(fake_ocr):
    options, calls = fake_ocr
    (options.input_dir / "nested").mkdir()
    for name, content in (("order 任意名称.jpg", b"one"), ("nested/copy.png", b"one"), ("invoice 无编号.pdf", b"two"), ("notes.txt", b"skip")):
        (options.input_dir / name).write_bytes(content)
    workspace = run_standalone(options)
    assert len(workspace.documents) == 2 and len(calls) == 2
    assert sorted(len(d.paths) for d in workspace.documents) == [1, 2]
    assert {d.kind for d in workspace.documents} == {"order", "invoice"}
    assert workspace.scan_issues[0]["code"] == "UNSUPPORTED_EXTENSION"
    assert len(workspace.groups) == 1 and workspace.groups[0].confirmation_method == "automatic"
    assert all(d.file_id.startswith("F-") and not d.reviewed for d in workspace.documents)


@pytest.mark.parametrize("change_text", [False, True])
def test_gpu_result_and_cache_preserve_manual_values_and_acknowledged_review(fake_ocr, monkeypatch, change_text):
    options, calls = fake_ocr
    (options.input_dir / "order.png").write_bytes(b"one")
    workspace = run_standalone(options)
    document = workspace.documents[0]
    document.overrides["items"] = ["人工商品"]
    document.reviewed = True
    save_workspace(workspace)
    factory = workflow.build_engine
    class GPU:
        runtime_info = {"device": "gpu:0", "name": "synthetic GPU"}
        artifact_fingerprint = "synthetic-gpu"
        def predict(self, path):
            value = factory().predict(path)
            if change_text:
                value = (replace(value[0], blocks=value[0].blocks + (block("独立备注", y=900),)),)
            return value
    monkeypatch.setattr(workflow, "build_engine", lambda *_: GPU())
    workspace = run_standalone(replace(options, force_reprocess=True))
    document = workspace.documents[0]
    assert document.values["items"] == ["人工商品"]
    assert document.reviewed == (not change_text)
    assert document.ocr_runtime["device"] == "gpu:0"
    document.reviewed = True
    save_workspace(workspace)
    count = len(calls)
    workspace = run_standalone(options)
    assert len(calls) == count
    assert workspace.documents[0].reviewed
    assert workspace.documents[0].values["items"] == ["人工商品"]


def test_native_pdf_is_kept_when_standalone_ocr_fails(fake_ocr, monkeypatch):
    from payment_info import pdf_text
    from standalone import extractor as standalone_extractor
    options, calls = fake_ocr
    (options.input_dir / "fail invoice.pdf").write_bytes(b"synthetic-pdf-placeholder")
    native_reader = lambda path: (invoice_page(),) if path.suffix == ".pdf" else ()
    monkeypatch.setattr(pdf_text, "read_pdf_text", native_reader)
    monkeypatch.setattr(standalone_extractor, "read_pdf_text", native_reader)
    workspace = run_standalone(options)
    document = workspace.documents[0]
    assert document.kind == "invoice" and document.values["invoice_amount"] == "113.00"
    assert document.values["field_sources"]["items"] == "pdf_text"
    assert document.field_status["ocr"] == "OCR_FAILED" and not document.reviewed
    assert any("辅助核验失败" in warning for warning in document.warnings)


def test_empty_and_only_invoice_inputs(fake_ocr):
    options, calls = fake_ocr
    workspace = run_standalone(options)
    assert not workspace.documents and not calls
    (options.input_dir / "invoice.pdf").write_bytes(b"invoice")
    workspace = run_standalone(options)
    assert workspace.documents[0].kind == "invoice"
    assert not suggestions(workspace)


def test_unknown_mixed_pdf_and_failed_file_do_not_stop_batch(fake_ocr):
    options, _ = fake_ocr
    for name in ("mixed.pdf", "unknown.png", "fail.jpg", "order.jpg"):
        (options.input_dir / name).write_bytes(name.encode())
    workspace = run_standalone(options)
    assert len(workspace.documents) == 4
    by_name = {Path(d.paths[0]).name: d for d in workspace.documents}
    assert by_name["mixed.pdf"].kind == "mixed"
    assert len(by_name["mixed.pdf"].page_types) == 2
    assert by_name["unknown.png"].kind == "unknown"
    assert by_name["fail.jpg"].field_status["ocr"] == "OCR_FAILED"
    assert by_name["order.jpg"].detected["payment_time"] is not None


def test_source_adapter_has_no_reimbursement_identity():
    payload = classify_and_extract(replace(source(), bx_id=""), (order_page(),))
    assert "bx_id" not in payload["detected"]


def test_extra_fields_and_invoice_date_never_becomes_payment_time(fake_ocr):
    options, _ = fake_ocr
    for name in ("order.png", "invoice.png"):
        (options.input_dir / name).write_bytes(name.encode())
    workspace = run_standalone(options)
    order = next(d for d in workspace.documents if d.kind == "order")
    invoice = next(d for d in workspace.documents if d.kind == "invoice")
    assert order.values["order_paid_amount"] == "113.00"
    assert order.values["merchant"] == "DEMO商店"
    assert order.values["items"] == ["打印纸"]
    assert invoice.values["invoice_date"] == "2026-08-17"
    assert invoice.values["payment_time"] is None
    assert invoice.values["seller"] == "DEMO商店"


def test_cache_rule_upgrade_and_type_override_reuse_ocr(fake_ocr, monkeypatch):
    options, calls = fake_ocr
    (options.input_dir / "order.png").write_bytes(b"order")
    workspace = run_standalone(options)
    document = workspace.documents[0]
    confirm_documents(workspace, [document.file_id])
    save_workspace(workspace)
    monkeypatch.setattr(workflow, "build_engine", lambda *_: pytest.fail("must reuse OCR"))
    restored = run_standalone(options)
    assert restored.documents[0].reviewed
    monkeypatch.setattr(workflow, "EXTRACTION_VERSION", "new-rules")
    upgraded = run_standalone(options)
    assert not upgraded.documents[0].reviewed
    reclassify(upgraded, document.file_id, "invoice")
    assert upgraded.documents[0].effective_kind == "invoice"
    assert upgraded.documents[0].values["payment_time"] is None
    assert len(calls) == 1


def test_input_output_validation(ws):
    with pytest.raises(ValueError, match="输入目录内"):
        validate_roots(Path(ws.input_root), Path(ws.input_root) / "output")
    with pytest.raises(ValueError, match="输入目录内"):
        validate_roots(Path(ws.input_root), Path(ws.input_root))
    with pytest.raises(ValueError, match="Git"):
        validate_roots(Path(ws.input_root), Path(__file__).parents[1] / "output")
    root, output = validate_roots(Path(ws.input_root), None)
    assert output.name == "input_识别整理结果"


def test_output_workspace_cannot_silently_switch_input(fake_ocr, tmp_path):
    options, _ = fake_ocr
    run_standalone(options)
    another = tmp_path / "other"
    another.mkdir()
    with pytest.raises(ValueError, match="其他输入"):
        run_standalone(replace(options, input_dir=another))


def test_suggestions_rank_top_three_and_never_auto_confirm(ws):
    order = doc(ws, "order.png", "order", order_numbers=["DEMO12345678"])
    for i in range(5):
        doc(ws, f"invoice{i}.pdf", "invoice", invoice_number=f"DEMO{i}", order_numbers=["DEMO12345678"] if i == 4 else [])
    proposed = suggestions(ws)
    assert len(proposed) == 3 and proposed[0].score >= 100
    assert proposed[0].invoice_id == ws.documents[-1].file_id
    assert not ws.groups and not order.reviewed
    reject_suggestion(ws, proposed[0].order_id, proposed[0].invoice_id)
    assert suggestions(ws)[0].state == "rejected"


def test_names_are_not_guessed_and_date_alone_is_insufficient(ws):
    doc(ws, "order.png", "order", merchant="DEMO店", order_paid_amount=None)
    doc(ws, "invoice.pdf", "invoice", seller="DEMO商店")
    assert not suggestions(ws)
    edit_document(ws, ws.documents[0].file_id, {"order_paid_amount": "113.00", "merchant": "ＤＥＭＯ 商店。"})
    proposed = suggestions(ws)[0]
    assert any("名称一致" in s for s in proposed.reasons)
    edit_document(ws, ws.documents[0].file_id, {"merchant": "DEMO"})
    assert any("名称不同" in s for s in suggestions(ws)[0].warnings)


def test_one_order_many_invoices_and_many_times(ws):
    order = doc(ws, "order.png", "order")
    second_order = doc(ws, "order2.png", "order", payment_time="2026-08-17T11:22:33")
    first = doc(ws, "invoice.pdf", "invoice", invoice_number="DEMO1", invoice_amount="13.00")
    second = doc(ws, "invoice2.pdf", "invoice", invoice_number="DEMO2", invoice_amount="100.00")
    group = create_group(ws, [d.file_id for d in (order, second_order, first, second)])
    summary = group_summary(ws, group)
    assert summary["confirmed"] and summary["payment_amount"] == "113.00"
    assert len(summary["payment_times"]) == 2
    assert not suggestions(ws)
    with pytest.raises(ValueError, match="已属于"):
        create_group(ws, [order.file_id, first.file_id])
    unlink_groups(ws, [order.file_id])
    assert not group_summary(ws, group)["confirmed"]


def test_invoice_number_conflict_cannot_be_confirmed(ws):
    order = doc(ws, "order.png", "order")
    first = doc(ws, "invoice.pdf", "invoice")
    second = doc(ws, "invoice2.pdf", "invoice", invoice_amount="114.00")
    with pytest.raises(ValueError, match="冲突"):
        create_group(ws, [order.file_id, first.file_id])
    set_excluded(ws, [second.file_id], True)
    assert create_group(ws, [order.file_id, first.file_id]).confirmed


def test_same_invoice_number_not_counted_twice_within_or_across_groups(ws):
    order = doc(ws, "order.png", "order")
    first = doc(ws, "invoice.pdf", "invoice")
    second = doc(ws, "invoice2.pdf", "invoice")
    group = create_group(ws, [order.file_id, first.file_id, second.file_id])
    assert group_summary(ws, group)["payment_amount"] == "113.00"
    unlink_groups(ws, [first.file_id])
    group = create_group(ws, [order.file_id, first.file_id])
    another = doc(ws, "order2.png", "order")
    with pytest.raises(ValueError, match="禁止重复"):
        create_group(ws, [another.file_id, second.file_id])


def test_missing_invoice_amount_never_outputs_partial_total(ws):
    order = doc(ws, "order.png", "order")
    first = doc(ws, "invoice.pdf", "invoice", invoice_number="DEMO1")
    second = doc(ws, "invoice2.pdf", "invoice", invoice_number="DEMO2", invoice_amount=None)
    group = create_group(ws, [d.file_id for d in (order, first, second)])
    assert group_summary(ws, group)["payment_amount"] is None


def test_edits_preserve_original_and_invalidate_group(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    group = create_group(ws, [order.file_id, invoice.file_id])
    original = dict(invoice.detected)
    edit_document(ws, invoice.file_id, {"invoice_amount": "12.3", "items": ["修正内容"]})
    assert invoice.values["invoice_amount"] == "12.30"
    assert invoice.detected == original
    assert not invoice.reviewed and not group.confirmed
    assert group_summary(ws, group)["payment_amount"] is None


@pytest.mark.parametrize("changes", [{"invoice_amount": "NaN"}, {"invoice_amount": "1.234"}, {"invoice_amount": "abc"},
                                     {"payment_time": "2026-02-30"}, {"payment_time": "昨天"}, {"items": "text"}, {"fake": "x"}])
def test_invalid_manual_values_rejected(ws, changes):
    document = doc(ws, "invoice.pdf", "invoice")
    with pytest.raises(ValueError):
        edit_document(ws, document.file_id, changes)
    assert not document.overrides


def test_date_only_correction_keeps_precision(ws):
    order = doc(ws, "order.png", "order")
    edit_document(ws, order.file_id, {"payment_time": "2026-08-16"})
    assert order.values["time_precision"] == "date"
    assert order.values["payment_time"] == "2026-08-16"


def test_restored_workspace_checks_source_hash_and_invalidate_groups(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    create_group(ws, [order.file_id, invoice.file_id])
    path = save_workspace(ws)
    assert load_workspace(path).groups[0].confirmed
    Path(order.paths[0]).write_bytes(b"changed")
    restored = load_workspace(path)
    assert not restored.groups[0].confirmed
    assert not restored.documents[0].active
    assert not restored.documents[0].reviewed
    assert group_summary(restored, restored.groups[0])["payment_amount"] is None


def test_rescan_changed_source_creates_new_id_and_preserves_invalid_history(fake_ocr):
    options, _ = fake_ocr
    path = options.input_dir / "order.png"
    path.write_bytes(b"old")
    first = run_standalone(options)
    old_id = first.documents[0].file_id
    confirm_documents(first, [old_id])
    save_workspace(first)
    path.write_bytes(b"new")
    second = run_standalone(options)
    assert len(second.documents) == 2
    assert not second.document(old_id).active
    assert any(d.active and d.file_id != old_id and not d.reviewed for d in second.documents)


def test_copy_preview_exact_destinations_keeps_original_and_never_overwrites(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    confirm_documents(ws, [order.file_id, invoice.file_id])
    original = {p: Path(p).read_bytes() for d in ws.documents for p in d.paths}
    plan = build_plan(ws)
    assert not Path(plan.batch_dir).exists()
    assert any("订单截图" in op.destination and "2026-08" in op.destination for op in plan.operations)
    report, outcomes = execute_plan(ws, plan)
    assert report.is_file() and all(o["status"] == "COPIED" for o in outcomes)
    for operation in plan.operations:
        target = Path(plan.batch_dir) / operation.destination
        assert target.is_file() and sha256_path(target) == ws.document(operation.file_id).file_hash
    assert original == {p: Path(p).read_bytes() for p in original}
    with pytest.raises(FileExistsError):
        execute_plan(ws, plan)
    assert build_plan(ws).batch_dir != plan.batch_dir


def test_copy_dedup_pending_and_unknown_date(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", invoice_date=None)
    duplicate = Path(ws.input_root) / "copy.pdf"
    duplicate.write_bytes(Path(invoice.paths[0]).read_bytes())
    invoice.paths.append(str(duplicate))
    unknown = doc(ws, "unknown.png", "unknown")
    order = doc(ws, "order.png", "order", payment_time=None)
    confirm_documents(ws, [order.file_id])
    plan = build_plan(ws)
    assert len(plan.operations) == 3
    by_id = {op.file_id: op.destination for op in plan.operations}
    assert by_id[invoice.file_id].startswith("发票")
    assert by_id[unknown.file_id].startswith("未识别文件")
    assert "日期未知" in by_id[order.file_id]


def test_changed_review_or_source_invalidates_preview(ws):
    invoice = doc(ws, "invoice.pdf", "invoice")
    plan = build_plan(ws)
    edit_document(ws, invoice.file_id, {"invoice_amount": "12.00"})
    with pytest.raises(ValueError, match="重新生成"):
        execute_plan(ws, plan)
    plan = build_plan(ws)
    Path(invoice.paths[0]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="重新生成"):
        execute_plan(ws, plan)
    assert not Path(plan.batch_dir).exists()


def test_one_copy_failure_does_not_stop_rest_and_manifest_records_it(ws, monkeypatch):
    doc(ws, "invoice.pdf", "invoice")
    doc(ws, "order.png", "order")
    original = exporter.shutil.copyfileobj
    calls = []

    def copy(source, dest, *args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("synthetic copy failure")
        return original(source, dest, *args)

    monkeypatch.setattr(exporter.shutil, "copyfileobj", copy)
    plan = build_plan(ws)
    report, outcomes = execute_plan(ws, plan)
    assert [o["status"] for o in outcomes] == ["COPY_FAILED", "COPIED"]
    assert report.is_file()
    assert json.loads((Path(plan.batch_dir) / "文件操作清单.json").read_text(encoding="utf-8")) == outcomes


def test_excel_json_and_literal_cells(ws):
    invoice = doc(ws, "invoice.pdf", "invoice", items=["=1+1"])
    report = export_reports(ws)
    book = load_workbook(report)
    assert book.sheetnames == ["顺序清单", "识别总览", "已确认业务组", "匹配建议", "订单明细", "发票明细", "待复核", "重复附件", "整理附件索引", "原件索引"]
    assert book["发票明细"]["E2"].value == "=1+1"
    assert book["发票明细"]["E2"].data_type == "s"
    data = json.loads((report.parent / "识别结果.json").read_text(encoding="utf-8"))
    assert data["workspace"]["documents"][0]["detected"]["invoice_amount"] == "113.00"
    assert book["已确认业务组"].max_row == 1
    assert book["发票明细"]["D2"].value == 113
    assert (report.parent / "复核工作区.json").is_file()
    book.close()


@pytest.mark.parametrize("name", ["CON", "NUL.txt", "COM1", 'a<>:"/\\|?*b', "...", "长" * 200])
def test_windows_safe_names(name):
    safe = safe_component(name)
    assert safe and len(safe) <= 70 and not safe.endswith((" ", "."))
    assert not any(c in safe for c in '<>:"/\\|?*')
    assert safe.upper().split(".")[0] not in ("CON", "NUL", "COM1")


def test_cli_needs_no_csv_and_does_not_accept_suggestions(fake_ocr):
    from standalone_cli import main, parse_args
    options, _ = fake_ocr
    for name in ("order.png", "invoice.pdf"):
        (options.input_dir / name).write_bytes(name.encode())
    assert main(["--input-dir", str(options.input_dir), "--output-dir", str(options.output_dir), "--no-auto-associate"]) == 0
    workspace = load_workspace(options.output_dir / "复核工作区.json")
    assert not workspace.groups and not any(d.reviewed for d in workspace.documents)
    assert suggestions(workspace)
    assert not list(options.output_dir.glob("整理批次_*"))
    assert main(["--workspace", str(options.output_dir / "复核工作区.json"), "--organize"]) == 0
    assert list(options.output_dir.glob("整理批次_*"))
    with pytest.raises(ValueError, match="工作区"):
        main(["--input-dir", str(options.input_dir), "--organize"])


@pytest.mark.parametrize('time_fields,expected',[
    ({'payment_time':None,'transaction_time_type':None},[]),
    ({'payment_time':None},[]),
    ({'transaction_time_type':None},[]),
    ({},['payment']),
    ({'transaction_time_type':'payment'},['payment']),
    ({'payment_time':None,'transaction_reference_time':'2026-08-16T12:34:56','transaction_time_type':'purchase'},['purchase']),
])
def test_group_report_missing_time_type_preserves_unknown(ws,time_fields,expected):
    order=doc(ws,'order.png','order',**time_fields)
    invoice=doc(ws,'invoice.pdf','invoice')
    group=create_group(ws,[order.file_id,invoice.file_id])
    report=export_reports(ws)
    assert group_summary(ws,group)['transaction_time_types']==expected
    payloads=[json.loads(p.read_text(encoding='utf-8')) for p in report.parent.glob('*.json')]
    assert next(p for p in payloads if 'workspace' in p)['groups'][0]['transaction_time_types']==expected
    book=load_workbook(report)
    try:assert book.worksheets[2].cell(2,8).value==(';'.join(expected) or None)
    finally:book.close()
    assert order.values.get('transaction_time_type')==time_fields.get('transaction_time_type')
