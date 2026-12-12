from dataclasses import replace
import json

import pytest

from order_date.models import OCRPage
from payment_info.extractor import extract_payment_time
from payment_info.models import file_from_payload, to_payload
from scripts.evaluate_orders import groups, predict, score
from scripts.order_assist import Assistant, evidence
from standalone.extractor import classify_and_extract
from test_payment_info import block, source


def page(*lines):
    return OCRPage(0, tuple(block(line, y=i*50, width=320) for i, line in enumerate(lines)),
                   page_size=(500, 600), coordinate_space="ocr_top_left", rotation=0)


def test_independent_purchase():
    p = page("下单时间：2026-10-01 12:34", "付款时间：2026-10-01 12:56", "实付总额：￥45")
    result = extract_payment_time(source(), (p,))
    assert result.purchase_time == "2026-10-01T12:34"
    assert result.payment_time == result.transaction_reference_time == "2026-10-01T12:56"
    assert result.order_paid_amount == 45
    assert file_from_payload(to_payload(result)) == result
    p = page("下单时间：2026-10-01 12:34")
    result = extract_payment_time(source(), (p,))
    assert result.purchase_time == result.transaction_reference_time and not result.payment_time


def test_same_value_two_orders():
    p = page("订单编号：012345678", "付款时间：2026-10-01 12:56", "实付：45",
             "订单编号：987654321", "付款时间：2026-10-01 12:56", "实付：45")
    doc = classify_and_extract(source(), (p,), "order")
    d = doc["detected"]
    assert doc["kind"] == "mixed"
    assert not any(d[k] for k in ("order_paid_amount", "purchase_time", "payment_time", "transaction_reference_time"))
    assert [len(a["candidates"]) for a in d["order_regions"]] == [2, 2]
    assert [r["amount"] for r in predict(doc)] == ["45.00", "45.00"]
    with pytest.raises(ValueError):
        evidence(p, d, [dict(number="012345678", amount="99", payment=None, purchase=None),
                        dict(number="012345678", amount="22", payment=None, purchase=None)])


def test_no_adjacent_digit_concatenation():
    p = page("订单号：12345678", "2026-10-01", "退款：￥34", "实付：￥99")
    assert extract_payment_time(source(), (p,)).order_numbers == ("12345678",)


def test_split_and_metrics():
    rows = [dict(hash=h, number=n, category="hard", purchase="?", payment=None, amount=a)
            for h,n,a in [("a","1","1"), ("b","1","1"), ("b","2","2"), ("c","3","3")]]
    split = groups(rows)
    assert split["a"] == split["b"] != split["c"]
    pred = {"b":[dict(number="1", amount="2", auto=["amount"]), dict(number="2", amount="2")]}
    c = score(rows[1:3], pred)["all"]
    assert c["wrong_auto_rate"] == 1 and c["cross"] == c["corrections"] == 1
    assert c["purchase_total"] == 0 and c["purchase_correct_rate"] is None


def test_vlm_rejects_invalid_and_reuses_evidence(tmp_path, monkeypatch):
    p = page("订单号：12345678", "退款：￥89", "实付：￥23")
    p = replace(p, blocks=tuple(replace(b, confidence=.6) for b in p.blocks))
    doc = classify_and_extract(source(), (p,))
    original = predict(doc)
    choice = dict(number="12345678", amount="89", purchase=None, payment=None)
    assert "amount" not in evidence(p, doc["detected"], [choice])[0]
    with pytest.raises(ValueError):
        evidence(p, doc["detected"], [dict(choice, number=None, amount=-1)])
    model = Assistant(tmp_path/"python", tmp_path/"model", tmp_path/"cache", tmp_path)
    path = tmp_path/"order.png"
    try:
        monkeypatch.setattr(model, "infer", lambda *_: [dict(choice, amount="23")])
        row = model(path, "a", [p], doc, original)[0]
        assert row["amount"] == "23.00" and row["evidence"]["amount"]["bbox"]
        def fail(*_):
            raise TimeoutError()
        monkeypatch.setattr(model, "infer", fail)
        assert model(path, "a", [p], doc, original)[0] == row
        assert model(path, "b", [p], doc, original) is original
        assert model.stats["hits"] == 1 and model.stats["failures"]["b"] == "TimeoutError"
        assert doc["detected"]["order_paid_amount"] is None
    finally:
        model.close()

def test_private_snapshot_is_immutable(tmp_path):
    from order_date.cache_db import OCRCache
    from order_date.hashing import sha256_path
    from scripts.evaluate_orders import run
    from standalone.models import Document
    from dataclasses import asdict

    path = tmp_path/"image.png"
    path.write_bytes(b"fixture")
    h = sha256_path(path)
    src = replace(source(file_hash=h), path=path)
    cache_path = tmp_path/"cache.sqlite3"
    p = page("订单号：12345678", "下单时间：2026-10-01 12:34", "实付总额：￥99")
    with OCRCache(cache_path) as cache:
        cache.store_success(src, "test", (p,))
    doc = Document("1", h, [str(path)], kind="order", overrides={"order_paid_amount": "200"})
    ws = tmp_path/"workspace.json"
    ws.write_text(json.dumps(dict(cache_path=str(cache_path), fingerprint="test", documents=[asdict(doc)])))
    before = [sha256_path(x) for x in (ws, cache_path, path)]
    run(ws, tmp_path/"template")
    truth = tmp_path/"template"/"labels.json"
    labels = json.loads(truth.read_text("utf8"))
    labels[0].update(number="12345678", amount="99", purchase="2026-10-01 12:34", payment=None)
    truth.write_text(json.dumps(labels))
    report = run(ws, tmp_path/"report", truth)
    assert report["combined"]["rules"]["all"]["corrections"] == 0
    assert report["combined"]["baseline"]["all"]["corrections"] == 3
    assert [sha256_path(x) for x in (ws, cache_path, path)] == before
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        run(ws, tmp_path/"stale", truth)


def test_conflicting_purchase_keeps_payment():
    p = page("下单时间：2026-10-01 10:00", "下单时间：2026-10-02 10:20",
             "付款时间：2026-10-01 10:30", "实付总额：￥20")
    result = extract_payment_time(source(), (p,))
    assert result.purchase_time is None
    assert result.payment_time == "2026-10-01T10:30"
    assert not result.transaction_reference_time
    assert result.status == "NEEDS_REVIEW"


def test_model_cannot_swap_distinct_order_amounts():
    p = page("订单编号：12345678", "实付款：99", "订单编号：87654321", "实付款：88")
    doc = classify_and_extract(source(), (p,))
    first = dict(number="12345678", amount="99", payment=None, purchase=None)
    second = dict(number="87654321", amount="88", payment=None, purchase=None)
    rows = evidence(p, doc["detected"], [first, second])
    assert [r["amount"] for r in rows] == ["99.00", "88.00"]
    with pytest.raises(ValueError, match="region"):
        evidence(p, doc["detected"], [dict(first, amount="88"), dict(second, amount="99")])


@pytest.mark.parametrize("label", ["退款", "应付", "优惠", "商品合计"])
def test_model_never_substitutes_other_money(label):
    p = page("订单编号：12345678", label + "：88")
    doc = classify_and_extract(source(), (p,))
    choice = dict(number="12345678", amount="88", payment=None, purchase=None)
    assert "amount" not in evidence(p, doc["detected"], [choice])[0]
