from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from order_date.models import OCRPage, OCRTextBlock, SourceFile
from payment_info.aggregator import aggregate_payments
from payment_info.extractor import extract_invoice, extract_payment_time


def block(text, x=0, y=0, width=100, confidence=.99, page=0):
    return OCRTextBlock(text, text, confidence, ((x, y), (x + width, y), (x + width, y + 20), (x, y + 20)), page)


def source(kind="order", name="BX1.png", file_hash="hash"):
    return SourceFile("BX1", Path(name), f"{kind}/{name}", file_hash, ".png", 1, 1)


def order_page(label="付款时间", value="2026-08-16 12:34:56"):
    return OCRPage(0, (block(label, y=40), block(value, x=130, y=40, width=230),
                       block("实付款：￥113.00", y=300, width=260)))


def invoice_page(amount="￥113.00", number="12345678", items=("*办公用品*打印纸",), page=0):
    blocks = [block("电子发票（增值税普通发票）", y=0),
              block("发票号码：" + number, x=400, y=30, width=260),
              block("项目名称", x=30, y=100), block("规格型号", x=300, y=100),
              block("金额", x=500, y=100), block("税额", x=650, y=100),
              block("价税合计（大写）", y=400, width=200),
              block("（小写）", x=400, y=400), block(amount, x=520, y=400),
              block("合计", y=360), block("100.00", x=500, y=360), block("13.00", x=650, y=360)]
    for i, text in enumerate(items):
        blocks.extend([block(text, x=20, y=150 + i * 40, width=200), block("50.00", x=500, y=150 + i * 40)])
    return OCRPage(page, tuple(replace(b, page_index=page) for b in blocks))


def test_payment_time_ignores_order_creation_and_delivery():
    page = order_page()
    page = replace(page, blocks=page.blocks + (block("创建时间", y=0), block("2026-08-15 11:22:33", x=130),
                                              block("发货时间", y=80), block("2026-08-17 01:02:03", x=130, y=80)))
    result = extract_payment_time(source(), (page,))
    assert result.payment_time == "2026-08-16T12:34:56"
    assert result.time_precision == "second"
    assert result.status == "AUTO_ACCEPTED"


@pytest.mark.parametrize("label", ["下单时间", "创建时间", "成交时间", "发货时间", "开票时间"])
def test_payment_time_never_falls_back_to_other_dates(label):
    result = extract_payment_time(source(), (order_page(label),))
    assert result.payment_time is None
    assert result.status == ("AUTO_ACCEPTED" if label == "下单时间" else "NEEDS_REVIEW")


@pytest.mark.parametrize("value,precision", [("2026-08-16", "date"), ("2026-08-16 00:00", "minute"), ("2026年8月16日 12:34:56", "second")])
def test_time_precision_is_not_fabricated(value, precision):
    result = extract_payment_time(source(), (order_page(value=value),))
    assert result.time_precision == precision
    if precision == "date":
        assert result.payment_time == "2026-08-16"
        assert result.field_status["transaction_reference_time"] == "AUTO_ACCEPTED"
    else:
        assert result.status == "AUTO_ACCEPTED"


def test_split_date_and_time_blocks():
    page = OCRPage(0, (block("支付时间", y=40), block("2026-08-16", x=130, y=40, width=120),
                       block("12:34:56", x=260, y=40)))
    result = extract_payment_time(source(), (page,))
    assert result.payment_time == "2026-08-16T12:34:56"
    assert len(result.time_candidates) == 1


def test_corrected_payment_date_requires_review():
    result = extract_payment_time(source(), (order_page(value="2O26-08-16 12:34:56"),))
    # The date parser only accepts a literal '20' prefix; a corrupt year must not be guessed.
    assert result.payment_time is None
    result = extract_payment_time(source(), (order_page(value="2026-O8-16 12:34:56"),))
    assert result.payment_time == "2026-08-16T12:34:56"
    assert result.status == "NEEDS_REVIEW"
    assert any("校正" in r for r in result.review_reasons)


def test_date_below_label_and_multiple_times():
    page = OCRPage(0, (block("支付时间"), block("2026-08-16 12:34", y=30, width=230)))
    assert extract_payment_time(source(), (page,)).payment_time == "2026-08-16T12:34"
    conflict = extract_payment_time(source(), (order_page(), replace(order_page(value="2026-08-17 12:34:56"), page_index=1)))
    assert conflict.payment_time is None
    assert len(conflict.time_candidates) == 2


def test_ambiguous_or_low_confidence_time_needs_review():
    page = order_page("创建时间/付款时间")
    assert extract_payment_time(source(), (page,)).status == "NEEDS_REVIEW"
    page = order_page()
    page = replace(page, blocks=tuple(replace(b, confidence=.6) for b in page.blocks))
    assert extract_payment_time(source(), (page,)).status == "NEEDS_REVIEW"


def test_invoice_uses_tax_inclusive_total_and_item_names():
    result = extract_invoice(source("invoice"), (invoice_page(items=("*办公用品*打印纸", "*服务*装订费")),))
    assert result.invoice_amount == Decimal("113.00")
    assert result.invoice_number == "12345678"
    assert result.items == ("*办公用品*打印纸", "*服务*装订费")
    assert result.status == "AUTO_ACCEPTED"


def test_plain_item_rows_are_not_joined():
    result = extract_invoice(source("invoice"), (invoice_page(items=("打印纸", "装订费")),))
    assert result.items == ("打印纸", "装订费")


def test_wrapped_item_and_multiple_pages():
    page = invoice_page()
    page = replace(page, blocks=page.blocks + (block("A4 白色", x=20, y=175, width=150),))
    second = invoice_page(items=("*服务*装订费",), page=1)
    result = extract_invoice(source("invoice"), (page, second))
    assert result.items == ("*办公用品*打印纸 A4 白色", "*服务*装订费")
    assert result.invoice_amount == Decimal("113.00")


@pytest.mark.parametrize("change,reason", [("red", "红字"), ("missing_total", "金额缺失"), ("list", "详见清单"), ("unsupported", "票种"), ("low", "置信度")])
def test_invoice_review_paths(change, reason):
    page = invoice_page(items=("详见清单",) if change == "list" else ("*办公用品*打印纸",))
    if change == "red":
        page = replace(page, blocks=page.blocks + (block("红字发票", y=450),))
    if change == "missing_total":
        page = replace(page, blocks=tuple(b for b in page.blocks if b.normalized_text != "￥113.00"))
    if change == "unsupported":
        page = replace(page, blocks=page.blocks[1:])
    if change == "low":
        page = replace(page, blocks=tuple(replace(b, confidence=.6) for b in page.blocks))
    result = extract_invoice(source("invoice"), (page,))
    assert result.status == "NEEDS_REVIEW"
    assert any(reason in r for r in result.review_reasons)


def test_conflicting_invoice_totals_and_negative_amount():
    page = invoice_page()
    page = replace(page, blocks=page.blocks + (block("小写：￥114.00", x=400, y=450, width=250),))
    assert extract_invoice(source("invoice"), (page,)).invoice_amount is None
    negative = extract_invoice(source("invoice"), (invoice_page(amount="-113.00"),))
    assert negative.invoice_amount == Decimal("-113.00")
    assert negative.status == "NEEDS_REVIEW"


def test_tax_and_unit_price_are_never_used_as_total():
    page = invoice_page()
    page = replace(page, blocks=tuple(b for b in page.blocks if bounds_y(b) != 400))
    result = extract_invoice(source("invoice"), (page,))
    assert result.invoice_amount is None


def bounds_y(b):
    return b.polygon[0][1]


def test_aggregation_duplicates_multiple_invoices_and_time_conflicts():
    order = extract_payment_time(source(), (order_page(),))
    invoice = extract_invoice(source("invoice", file_hash="i1"), (invoice_page(),))
    copy = replace(invoice, source_file="invoice/BX1(1).png", file_hash="different-encoding")
    second = extract_invoice(source("invoice", file_hash="i2"), (invoice_page(amount="￥22.00", number="87654321"),))
    summary = aggregate_payments(["BX1"], (order, invoice, copy, second))[0]
    assert summary.payment_amount == Decimal("135.00")
    assert summary.status == "AUTO_ACCEPTED"
    assert len(summary.source_files) == 4
    assert len(summary.items) == 2
    other_time = extract_payment_time(source(file_hash="o2"), (order_page(value="2026-08-17 12:34:56"),))
    summary = aggregate_payments(["BX1"], (order, other_time, invoice))[0]
    assert summary.payment_time is None
    assert summary.status == "NEEDS_REVIEW"
    assert len(summary.time_candidates) == 2


def test_same_invoice_number_conflict_does_not_produce_a_total():
    invoice = extract_invoice(source("invoice"), (invoice_page(),))
    conflict = replace(invoice, invoice_amount=Decimal("114.00"), file_hash="other")
    result = aggregate_payments(["BX1"], (invoice, conflict))[0]
    assert result.payment_amount is None
    assert any("号码金额或内容冲突" in r for r in result.review_reasons)


def test_missing_files_multiple_orders_and_no_csv_fallback():
    empty = aggregate_payments(["BX1"], ())[0]
    assert empty.payment_amount is None and empty.payment_time is None and not empty.items
    assert set(empty.review_reasons) == {"缺少订单截图", "缺少发票"}
    order = extract_payment_time(source(), (order_page(),))
    result = aggregate_payments(["BX1"], (replace(order, order_numbers=("12345678", "87654321")),))[0]
    assert result.status == "NEEDS_REVIEW"
    assert any("多个订单" in r for r in result.review_reasons)


def test_incomplete_invoice_set_never_outputs_partial_total():
    invoice = extract_invoice(source("invoice", file_hash="i1"), (invoice_page(),))
    missing = replace(invoice, file_hash="i2", invoice_number="87654321", invoice_amount=None, status="NEEDS_REVIEW")
    result = aggregate_payments(["BX1"], (invoice, missing))[0]
    assert result.payment_amount is None
