from dataclasses import replace
from decimal import Decimal

import pytest

from order_date.models import OCRPage
from payment_info.extractor import extract_payment_time
from payment_info.models import file_from_payload, to_payload
from payment_info.order_paid import extract_order_paid
from standalone.review import suggestions, edit_document
from standalone.source_preview import anchors, project_box
from test_payment_info import block, source
from test_standalone import doc, ws
from standalone.exporter import export_reports
from openpyxl import load_workbook


def paid(*blocks):
    return extract_order_paid((OCRPage(0, blocks, page_size=(800, 600),
                                       coordinate_space="ocr_top_left", rotation=0),))


@pytest.mark.parametrize("label", ["实付款", "实付", "实付金额", "实际付款", "实际支付金额", "合计实付"])
@pytest.mark.parametrize("number,value", [("￥113", "113.00"), ("113.5元", "113.50"), ("￥１，２３４．５０", "1234.50"), ("0", "0.00")])
def test_explicit_paid_labels_and_decimal(label, number, value):
    result = paid(block(label + "：" + number, width=300))
    assert result["order_paid_amount"] == Decimal(value)
    assert result["status"] == "AUTO_ACCEPTED"


@pytest.mark.parametrize("label", ["合计", "应付款", "支付金额"])
def test_uncertain_labels_are_only_candidates(label):
    result = paid(block(label + "：￥113.00", width=300))
    assert result["order_paid_amount"] is None
    assert result["order_paid_candidates"][0]["value"] == "113.00"
    assert result["review_reasons"]


@pytest.mark.parametrize("text", ["退款实付款：113.00", "商品单价：113", "运费：113", "待支付金额：113",
    "定金实付款：113", "尾款实付：113", "实付款：1O.00", "实付款：113.000", "实付款：-113.00",
    "实付款：1 13.00", "实付款：2026-11-11", "实付款：113优惠20"])
def test_no_price_refund_installment_or_digit_repair(text):
    result = paid(block(text, width=300))
    assert result["order_paid_amount"] is None
    assert result["status"] == "NEEDS_REVIEW"


def test_geometry_right_then_below_and_no_crossing_other_label():
    result = paid(block("实付款"), block("￥113.00", x=150), block("￥999", y=30))
    assert result["order_paid_amount"] == Decimal("113")
    assert result["order_paid_candidates"][0]["bbox"] == [150, 0, 250, 20]
    result = paid(block("实付款"), block("113.5", y=35))
    assert result["order_paid_amount"] == Decimal("113.5")
    result = paid(block("实付款"), block("运费", x=120), block("￥9.00", x=260))
    assert result["order_paid_amount"] is None


def test_fuzzy_low_confidence_and_non_cny_always_review():
    for b in (block("实付金领：113.00", width=300), block("实付款：113.00", confidence=.6),
              block("实付款：$113.00"), block("实付款：USD113.00")):
        result = paid(b)
        assert result["order_paid_amount"] is None
        assert result["order_paid_candidates"]
        assert result["review_reasons"]


def test_duplicates_conflicts_and_explicit_over_uncertain():
    result = paid(block("实付款：113"), block("实付金额：113.00", y=50))
    assert result["order_paid_amount"] == Decimal("113")
    assert len(result["order_paid_candidates"]) == 1
    assert len(result["order_paid_candidates"][0]["occurrences"]) == 2
    conflict = paid(block("实付款：113"), block("实付款：114", y=50))
    assert conflict["order_paid_amount"] is None
    assert any("不同金额" in r for r in conflict["review_reasons"])
    result = paid(block("实付款：113"), block("合计：150", y=50))
    assert result["order_paid_amount"] == Decimal("113")


def test_broken_other_explicit_value_and_separate_foreign_symbol_need_review():
    result = paid(block("实付款：113"), block("实际付款金额：1O.00", y=50))
    assert result["order_paid_amount"] is None
    assert any("可靠金额" in r for r in result["review_reasons"])
    result = paid(block("实付款"), block("$", x=130), block("113", x=155))
    assert result["order_paid_amount"] is None
    assert any("非人民币" in r for r in result["review_reasons"])


def test_shared_result_roundtrip_and_missing_does_not_change_time_status():
    page = OCRPage(0, (block("付款时间：2026-08-16 12:34:56", width=400), block("实付款：113", y=50)))
    result = extract_payment_time(source(), (page,))
    assert result.order_paid_amount == Decimal("113.00")
    assert file_from_payload(to_payload(result)) == result
    legacy = to_payload(result)
    legacy.pop("order_paid_amount")
    legacy.pop("order_paid_candidates")
    assert file_from_payload(legacy).order_paid_amount is None
    missing = extract_payment_time(source(), (replace(page, blocks=page.blocks[:1]),))
    assert missing.field_status["payment_time"] == "AUTO_ACCEPTED"
    assert missing.field_status["order_paid_amount"] == "NEEDS_REVIEW"


def test_unverified_amount_cannot_score_but_manual_amount_can(ws):
    order = doc(ws, "order.png", "order")
    doc(ws, "invoice.pdf", "invoice")
    order.field_status["order_paid_amount"] = "NEEDS_REVIEW"
    assert suggestions(ws) == []
    edit_document(ws, order.file_id, {"order_paid_amount": "113"})
    assert suggestions(ws)[0].score >= 40


def test_unverified_invoice_cannot_increase_amount_score(ws):
    order = doc(ws, "order.png", "order", order_numbers=["DEMO12345678"])
    invoice = doc(ws, "invoice.pdf", "invoice", order_numbers=["DEMO12345678"])
    invoice.field_status["invoice_amount"] = "NEEDS_REVIEW"
    suggestion = suggestions(ws)[0]
    assert all("订单实付与发票价税合计一致" != reason for reason in suggestion.reasons)
    edit_document(ws, invoice.file_id, {"invoice_amount": "113"})
    assert suggestions(ws)[0].score == suggestion.score + 40


def test_standalone_report_keeps_order_and_invoice_amounts_separate(ws):
    order = doc(ws, "order.png", "order", order_paid_amount="110.00")
    doc(ws, "invoice.pdf", "invoice", invoice_amount="113.00")
    order.detected["order_paid_candidates"] = paid(block("实付款：110"))["order_paid_candidates"]
    report = export_reports(ws)
    book = load_workbook(report)
    overview = book["识别总览"]
    headers = [c.value for c in overview[1]]
    assert overview.cell(2, headers.index("订单实付款")+1).value == 110
    assert overview.cell(2, headers.index("发票金额")+1).value is None
    detail = book["订单明细"]
    headers = [c.value for c in detail[1]]
    assert detail.cell(2, headers.index("订单实付款")+1).value == 110
    assert '110.00' in detail.cell(2, headers.index("实付款候选及定位")+1).value
    book.close()


def test_amount_evidence_anchor_uses_page_coordinates(ws):
    order = doc(ws, "order.png", "order")
    result = paid(block("实付款"), block("113", x=150, confidence=.6))
    order.detected["order_paid_candidates"] = result["order_paid_candidates"]
    order.detected["order_paid_amount"] = None
    order.field_status["order_paid_amount"] = result["status"]
    point = next(p for p in anchors(order) if p.field == "order_paid_amount")
    assert project_box(point, 800, 600) == (150, 0, 250, 20)
    assert any("置信度" in b for b in point.basis)
