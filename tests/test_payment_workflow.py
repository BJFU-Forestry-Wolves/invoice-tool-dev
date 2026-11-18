import json
from dataclasses import replace
from pathlib import Path

import pytest
from openpyxl import load_workbook

from order_date.cache_db import OCRCache
from payment_info import workflow
from payment_info.cache import PaymentRuleCache
from payment_info.models import RULE_VERSION
from payment_info.workflow import WorkflowOptions, run_payment_workflow
from test_payment_info import invoice_page, order_page


def prepare(tmp_path, monkeypatch, fail_invoice=False):
    csv = tmp_path / "input.csv"
    csv.write_text("编号,上传人,用途（必填）,税后金额,发票,订单截图\nBX1,测试,=1+1,999.99,BX1.png,BX1.png\n", encoding="utf-8-sig")
    root = tmp_path / "attachments"
    for folder, data in (("订单截图", b"order"), ("发票", b"invoice")):
        (root / folder).mkdir(parents=True)
        (root / folder / "BX1.png").write_bytes(data)
    calls = []

    class Engine:
        def predict(self, path):
            calls.append(path)
            if path.parent.name == "发票":
                if fail_invoice:
                    raise ValueError("test OCR failure")
                return (invoice_page(),)
            return (order_page(),)

    monkeypatch.setattr(workflow, "build_engine", lambda *_: Engine())
    monkeypatch.setattr(workflow, "fingerprint_without_loading_engine", lambda _: "fake-engine")
    return WorkflowOptions(csv, root, tmp_path / "output"), calls


def test_native_pdf_survives_failed_ocr(tmp_path, monkeypatch):
    from payment_info import pdf_text
    options, _ = prepare(tmp_path, monkeypatch, fail_invoice=True)
    path = options.attach_root / "发票" / "BX1.png"
    path.rename(path.with_suffix(".pdf"))
    monkeypatch.setattr(pdf_text, "read_pdf_text", lambda p: (invoice_page(),) if p.suffix == ".pdf" else ())
    result = run_payment_workflow(options)
    payload = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    invoice = next(row for row in payload["files"] if row["kind"] == "invoice")
    assert invoice["invoice_amount"] == "113.00"
    assert invoice["items"] and invoice["field_sources"]["items"] == "pdf_text"
    assert invoice["field_status"]["ocr"] == "OCR_FAILED"
    assert invoice["status"] == "NEEDS_REVIEW"


def test_workflow_json_excel_consistency_and_cache(tmp_path, monkeypatch):
    options, calls = prepare(tmp_path, monkeypatch)
    events = []
    result = run_payment_workflow(options, events.append)
    assert (result.total_files, result.accepted, result.review, result.failed) == (2, 1, 0, 0)
    data = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    summary = data["summaries"][0]
    assert summary["payment_amount"] == "113.00"
    order = next(row for row in data["files"] if row["kind"] == "order")
    assert order["order_paid_amount"] == "113.00"
    assert order["order_paid_candidates"][0]["value"] == "113.00"
    assert summary["payment_time"] == "2026-08-16T12:34:56"
    book = load_workbook(result.report_path)
    assert book.sheetnames == ["支付汇总", "订单识别明细", "发票识别明细", "待复核", "原件索引"]
    assert book["支付汇总"].cell(2, book["支付汇总"].max_column).hyperlink.location == "'原件索引'!A2"
    detail = book["订单识别明细"]
    assert detail["P2"].value == float(order["order_paid_amount"])
    assert detail["P2"].number_format == "0.00"
    assert detail.cell(2, detail.max_column).hyperlink.target.startswith("file:///")
    assert book["支付汇总"]["D2"].value == 113
    assert book["支付汇总"]["B2"].value == summary["payment_time"]
    assert book["支付汇总"]["N2"].value == "=1+1"
    assert book["支付汇总"]["N2"].data_type == "s"
    assert book["支付汇总"]["O2"].value == "999.99"
    assert book["待复核"].max_row == 1
    book.close()
    assert len(calls) == 2
    monkeypatch.setattr(workflow, "build_engine", lambda *_: pytest.fail("cached run must not initialize OCR"))
    again = run_payment_workflow(options)
    cached = json.loads(again.result_json_path.read_text(encoding="utf-8"))
    assert cached["stats"] == {"rule_cache_hits": 2, "ocr_cache_hits": 2}
    monkeypatch.setattr(workflow, "RULE_VERSION", "payment-test-upgrade")
    upgraded = run_payment_workflow(options)
    data = json.loads(upgraded.result_json_path.read_text(encoding="utf-8"))
    assert data["stats"] == {"rule_cache_hits": 0, "ocr_cache_hits": 2}
    assert len(calls) == 2
    assert events[-1]["stage"] == "excel"


def test_ocr_failure_isolated_and_missing_attachments_reviewed(tmp_path, monkeypatch):
    options, _ = prepare(tmp_path, monkeypatch, fail_invoice=True)
    result = run_payment_workflow(options)
    assert result.failed == 1 and result.review == 1
    data = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    assert data["summaries"][0]["payment_amount"] is None
    assert data["summaries"][0]["payment_time"] is not None
    assert len(data["files"]) == 2


def test_missing_directory_and_invalid_filename_are_reported(tmp_path, monkeypatch):
    options, _ = prepare(tmp_path, monkeypatch)
    (options.attach_root / "发票" / "BX1.png").unlink()
    (options.attach_root / "发票").rmdir()
    (options.attach_root / "订单截图" / "unmatched.png").write_bytes(b"other")
    result = run_payment_workflow(options)
    data = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    assert {i["code"] for i in data["scan_issues"]} == {"MISSING_DIRECTORY", "INVALID_BX_FILENAME"}
    assert "缺少发票" in data["summaries"][0]["review_reasons"]
    assert result.review == 1


def test_cache_preserves_decimal_and_field_types(tmp_path, monkeypatch):
    options, _ = prepare(tmp_path, monkeypatch)
    result = run_payment_workflow(options)
    data = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    invoice = next(f for f in data["files"] if f["kind"] == "invoice")
    with OCRCache(options.output_dir / ".order_date_cache.sqlite3") as cache:
        rules = PaymentRuleCache(cache)
        hit = rules.get(invoice["file_hash"], "invoice", "fake-engine", invoice["rule_version"])
        assert str(hit.invoice_amount) == "113.00"
        assert isinstance(hit.items, tuple)
        assert rules.get(invoice["file_hash"], "invoice", "changed-engine", RULE_VERSION) is None
        assert rules.get(invoice["file_hash"], "invoice", "fake-engine", "changed-rules") is None


def test_workflow_rejects_output_inside_repository(tmp_path):
    with pytest.raises(ValueError, match="Git"):
        run_payment_workflow(WorkflowOptions(tmp_path / "input.csv", tmp_path, Path(__file__).parents[1] / "private-output"))


def test_payment_cli_options():
    from payment_info_cli import parse_args
    args = parse_args(["--csv", "a.csv", "--attach-root", "attachments", "--output-dir", "output", "--force-reprocess"])
    assert args.force_reprocess and args.csv == Path("a.csv")


def test_forced_ocr_still_deduplicates_identical_files(tmp_path, monkeypatch):
    options, calls = prepare(tmp_path, monkeypatch)
    (options.attach_root / "发票" / "BX1(1).png").write_bytes(b"invoice")
    result = run_payment_workflow(replace(options, force_reprocess=True))
    assert len(calls) == 2 and result.total_files == 3
    data = json.loads(result.result_json_path.read_text(encoding="utf-8"))
    assert data["summaries"][0]["payment_amount"] == "113.00"
    assert len(data["files"]) == 3


def test_gui_worker_payment_only_and_both_reports(tmp_path, monkeypatch):
    import queue
    from types import SimpleNamespace
    import invoice_attachment_gui as gui

    options, _ = prepare(tmp_path, monkeypatch)
    payment_calls = []
    order_calls = []

    def payment(options, callback):
        payment_calls.append(options)
        return SimpleNamespace(report_path=tmp_path / "payment.xlsx")

    def order(options, callback):
        order_calls.append(options)
        return SimpleNamespace(report_path=tmp_path / "order.xlsx")

    monkeypatch.setattr(gui, "run_payment_workflow", payment)
    monkeypatch.setattr(gui, "run_order_date_workflow", order)
    monkeypatch.setattr(gui.processor, "main", lambda *_: pytest.fail("organize task must not run"))
    app = SimpleNamespace(event_queue=queue.Queue())
    app._publish_progress=lambda payload:gui.InvoiceAttachmentApp._publish_progress(app,payload)
    for with_order in (False, True):
        gui.InvoiceAttachmentApp._run_worker(app, options.csv_path, options.attach_root, options.output_dir,
                                             "", True, False, with_order, True, False, True)
        events = []
        while not app.event_queue.empty():
            events.append(app.event_queue.get_nowait())
        assert not any(event == "error" for event, _ in events)
        payload = next(payload for event, payload in events if event == "done")
        assert len(payload["report_paths"]) == (2 if with_order else 1)
        assert payload["report_path"] == tmp_path / "payment.xlsx"
    assert len(payment_calls) == 2 and len(order_calls) == 1


def test_gui_payment_only_allows_missing_source_subdirectories(tmp_path):
    from types import SimpleNamespace
    import invoice_attachment_gui as gui

    class Var:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    csv = tmp_path / "input.csv"
    csv.write_text("", encoding="utf-8")
    app = SimpleNamespace(csv_path=Var(str(csv)), attach_root=Var(str(tmp_path)), output_dir=Var(str(tmp_path / "out")),
                          organize_task=Var(False), order_date_task=Var(False), payment_info_task=Var(True), name_template=Var(""))
    assert gui.InvoiceAttachmentApp._validate_inputs(app)[0] == csv
