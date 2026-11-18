import copy
from dataclasses import replace
from pathlib import Path

import pytest

from standalone.auto_link import AMOUNT_DATE_VERSION, auto_link
from standalone.group_audit import group_inventory
from standalone.models import Workspace
from standalone.review import create_group, edit_document, load_workspace, save_workspace, verify_sources
from standalone.workflow import run_standalone
from test_standalone import doc, ws, fake_ocr


@pytest.mark.parametrize("invoice_day,reference,accepted", [
    ("2026-08-16", "2026-08-16T23:59:59", True),
    ("2026-08-17", "2026-08-16", True),
    ("2026-08-15", "2026-08-16", False),
    (None, "2026-08-16", False),
    ("2026-08-16", None, False),
    ("invalid", "2026-08-16", False),
])
def test_amount_date_default_ignores_content_and_uses_date_only(ws, invoice_day, reference, accepted):
    order = doc(ws, "o.png", "order", transaction_reference_time=reference,
        items=["订单原文"], merchant="店铺A", order_numbers=["1111111111"])
    invoice = doc(ws, "i.pdf", "invoice", invoice_date=invoice_day,
        items=["票面简称"], seller="公司B", order_numbers=["9999999999"])
    before = [(d.reviewed, copy.deepcopy(d.overrides), list(d.warnings)) for d in ws.documents]
    assert bool(auto_link(ws)) == accepted
    assert before == [(d.reviewed, d.overrides, d.warnings) for d in ws.documents]
    if accepted:
        group = ws.groups[-1]
        assert group.association_mode == "amount-date" and group.association_version == AMOUNT_DATE_VERSION
        assert group.association_snapshot[order.file_id]["transaction_reference_time"] == reference
        assert group.warnings and group.association_evidence
    else:
        assert ws.association_diagnostics[order.file_id]


@pytest.mark.parametrize("duplicate", ["order", "invoice"])
def test_duplicate_amount_stays_manual_even_if_date_eliminates_other_candidate(ws, duplicate):
    order = doc(ws, "o.png", "order", transaction_reference_time="2026-08-16")
    invoice = doc(ws, "i.pdf", "invoice", invoice_date="2026-08-16")
    if duplicate == "order":
        doc(ws, "other.png", "order", transaction_reference_time="2026-08-20")
    else:
        doc(ws, "other.pdf", "invoice", invoice_number="99999999", invoice_date="2026-08-01")
    assert not auto_link(ws)
    for document in (order, invoice):
        assert "同金额存在多个候选，需要单独确认" in ws.association_diagnostics[document.file_id]


def test_zero_duplicate_encodings_and_manual_rejection(ws):
    order = doc(ws, "o.png", "order", order_paid_amount="0.00")
    a = doc(ws, "a.pdf", "invoice", invoice_amount="0")
    b = doc(ws, "b.pdf", "invoice", invoice_amount="0")
    ws.rejected = [[order.file_id, b.file_id]]
    assert auto_link(ws) == []
    ws.rejected = []
    assert len(auto_link(ws)) == 1
    assert len(ws.groups[0].file_ids) == 2
    counts, _ = group_inventory(ws)
    assert counts == dict(confirmed=1, manual=0, automatic=1, orders=1, invoices=1, invalid=0)


@pytest.mark.parametrize("case", ["different_amount", "unverified", "missing_amount", "excluded", "conflicting_number", "changed_source"])
def test_amount_date_blocks_invalid_records(ws, case):
    order = doc(ws, "o.png", "order")
    invoice = doc(ws, "i.pdf", "invoice")
    if case == "different_amount": invoice.detected["invoice_amount"] = "114"
    if case == "unverified": order.field_status["order_paid_amount"] = "NEEDS_REVIEW"
    if case == "missing_amount": order.detected["order_paid_amount"] = None
    if case == "excluded": invoice.excluded = True
    if case == "conflicting_number": doc(ws, "conflict.pdf", "invoice", invoice_amount="114")
    if case == "changed_source": Path(order.paths[0]).write_bytes(b"changed")
    assert not auto_link(ws)


def test_mode_switch_keeps_existing_groups_and_rechecks_changed_basis(ws):
    order = doc(ws, "o.png", "order")
    invoice = doc(ws, "i.pdf", "invoice")
    assert len(auto_link(ws, mode="strict")) == 1
    old = ws.groups[0]
    ws.association_settings["mode"] = "amount-date"
    assert auto_link(ws) == [] and old.confirmed
    save_workspace(ws)
    restored = load_workspace(Path(ws.output_root) / "复核工作区.json")
    assert restored.groups[0].confirmed and restored.groups[0].association_mode == "strict"
    edit_document(restored, order.file_id, {"order_paid_amount": "114"})
    assert not restored.groups[0].confirmed


def test_inventory_does_not_count_singly_confirmed_and_preserves_manual_multis(ws):
    o = doc(ws, "o.png", "order")
    a = doc(ws, "a.pdf", "invoice", invoice_amount="50", invoice_number="11111111")
    b = doc(ws, "b.pdf", "invoice", invoice_amount="63", invoice_number="22222222")
    group = create_group(ws, [o.file_id, a.file_id, b.file_id])
    single = doc(ws, "single.png", "order")
    single.reviewed = True
    assert not auto_link(ws)
    counts, rows = group_inventory(ws)
    assert counts["confirmed"] == 1 and counts["invoices"] == 2 and counts["orders"] == 1
    assert rows[0]["summary"]["payment_amount"] == "113"
    assert len(rows[0]["members"]) == 3
    Path(a.paths[0]).write_bytes(b"different")
    verify_sources(ws)
    counts, rows = group_inventory(ws)
    assert counts["confirmed"] == 0 and counts["invalid"] == 1
    assert not group.confirmed and rows[0]["summary"]["payment_amount"] is None


def test_modes_survive_scanning_and_cli_override(fake_ocr):
    from standalone_cli import main
    options, calls = fake_ocr
    for name in ("order.png", "invoice.pdf"):
        (options.input_dir / name).write_bytes(name.encode())
    first = run_standalone(replace(options, association_mode="strict", auto_associate=False))
    assert first.association_settings["mode"] == "strict"
    second = run_standalone(options)
    assert second.association_settings["mode"] == "strict" and second.groups[0].association_mode == "strict"
    path = Path(second.output_root) / "复核工作区.json"
    assert main(["--workspace", str(path), "--association-mode", "amount-date", "--auto-associate"]) == 0
    restored = load_workspace(path)
    assert restored.association_settings["mode"] == "amount-date"
    assert restored.groups[0].confirmed and restored.groups[0].association_mode == "strict"
    assert len(calls) == 2
    payload = restored.payload()
    payload.pop("association_settings")
    from standalone.auto_link import association_mode
    assert association_mode(Workspace.from_payload(payload)) == "amount-date"
