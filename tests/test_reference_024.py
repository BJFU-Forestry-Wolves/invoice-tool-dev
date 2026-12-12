from dataclasses import replace
from decimal import Decimal

import pytest

from payment_info.extractor import extract_payment_time
from payment_info.order_paid import extract_order_paid
from payment_info.reference import apply_policy, policy
from standalone.extractor import classify_and_extract
from standalone.models import Document
from standalone.review import edit_document
from test_order_assistance import page
from test_payment_info import block, source
from test_standalone import ws


def extract(*lines):
    return extract_payment_time(source(), (page(*lines),))


@pytest.mark.parametrize("value,expected", [
    ("2026-11-1210:23:45", "2026-11-12T10:23:45"),
    ("2026年11月12日10:23", "2026-11-12T10:23"),
    ("2026/11/12 10:23", "2026-11-12T10:23"),
    ("2026.11.12", "2026-11-12"),
])
def test_formats(value, expected):
    r = extract("下单时间：" + value)
    assert r.transaction_reference_time == expected
    assert r.transaction_time_type == "purchase" and not r.payment_time


def test_selection():
    r = extract("下单时间：2026-11-12 23:58", "支付日期：2026-11-13")
    assert r.transaction_reference_time == "2026-11-13"
    assert r.field_status["transaction_reference_time"] == "AUTO_ACCEPTED"
    assert not extract("支付日期：2026-11-13", "扣款时间：2026-11-14").transaction_reference_time
    assert not extract("支付日期：2026-11-11", "下单时间：2026-11-12").transaction_reference_time
    r = extract("支付时间：2026-11-13", "扣款时间：2026-11-13 01:23")
    assert r.transaction_reference_time == "2026-11-13T01:23"
    r = extract("订单创建时间：2026-11-12")
    assert r.transaction_time_type == "creation" and r.field_status["transaction_reference_time"] == "NEEDS_REVIEW"
    r = extract("成交时间：2026-11-12")
    assert not r.transaction_reference_time and r.time_candidates[0].time_type == "completion"


def test_weak_payment():
    p = page("下单时间：2026-11-12", "支付日期：2026-11-13")
    p = replace(p, blocks=(p.blocks[0], replace(p.blocks[1], confidence=.6)))
    r = extract_payment_time(source(), (p,))
    assert r.transaction_reference_time == "2026-11-12" and "疑似" in r.reference_selection_reason
    assert r.field_status["transaction_reference_time"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("label", ["退款时间", "付款截止时间", "物流更新时间", "活动时间", "售后时间", "预计付款时间"])
def test_excluded(label):
    assert extract(label+"：2026-11-11").transaction_reference_time is None


def test_date_policy_and_restore(ws):
    p = page("下单时间：2026-11-12", "订单创建时间：2026-11-11")
    doc = Document("id","hash",[], **classify_and_extract(source(), (p,)))
    ws.documents.append(doc)
    apply_policy(doc, {"purchase": False})
    assert doc.values["transaction_time_type"] == "creation"
    edit_document(ws,"id",{"transaction_reference_time":"2026-11-14","transaction_time_type":"completion",
                           "order_paid_amount":"10"})
    apply_policy(doc, {"enabled": False})
    assert doc.values["transaction_reference_time"] == "2026-11-14"
    edit_document(ws,"id",{"restore_reference": True})
    assert not doc.values["transaction_reference_time"] and doc.values["order_paid_amount"]=="10.00"
    apply_policy(doc, {})
    assert doc.values["transaction_reference_time"] == "2026-11-12" and not doc.values["payment_time"]
    with pytest.raises(ValueError):
        policy({"purchase": "false"})


def test_amount_layouts():
    def read(left,right):
        return extract_order_paid((replace(page(left), blocks=(block(left), block(right,x=250))),))
    assert read("实付款", "共减 ¥12.00 合计 ¥89.00 >")["order_paid_amount"] == Decimal("89")
    assert read("实付款共减¥10", "¥89")["order_paid_amount"] == 89
    assert extract("实付：¥89（免运费）").order_paid_amount == 89
    assert not extract("实付 ¥89，退款 ¥10").order_paid_amount
    assert not extract("定金 ¥10，尾款 ¥79").order_paid_amount
    r = read("先享后付", "共减¥12合计¥89 >")
    assert r["order_paid_amount"] is None and r["order_paid_candidates"][0]["value"] == "89.00"
    assert not read("实付款","共减¥10合计¥20合计¥30")["order_paid_amount"]


def test_copy_context():
    p = replace(page("订单信息"), blocks=(block("订单信息"),block("123456789012",x=150),block("复制",x=255)))
    assert extract_payment_time(source(), (p,)).order_numbers == ("123456789012",)
    assert not extract_payment_time(source(), (replace(p,blocks=p.blocks[:2]),)).order_numbers
    assert not extract_payment_time(source(), (replace(p,blocks=(*p.blocks,block("支付宝交易号",x=45))),)).order_numbers
