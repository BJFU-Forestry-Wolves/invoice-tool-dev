from dataclasses import replace
from pathlib import Path

import pytest

from order_date.models import OCRPage
from payment_info.extractor import extract_payment_time
from payment_info.item_verifier import order_items
from standalone.models import Document
from standalone.review import confirm_documents, load_workspace, save_workspace
from standalone.source_preview import anchors as problem_anchors
from standalone.workflow import run_standalone
from test_payment_info import block, source
from test_standalone import fake_ocr


def card_page(titles=("DEMO-A 控制模块",), specs=("型号：DEMO-A;24V",), quantity=True, price=True, actions=True):
    blocks = [block("淘宝订单详情", x=20, y=0), block("包裹1(共2件)", x=20, y=30),
              block("测试电子店", x=20, y=70, width=200), block("查看交易快照", x=600, y=70),
              block("实付款", x=900, y=100), block("¥100.00", x=1100, y=100),
              block("收货地址：测试路", x=900, y=150)]
    for i, title in enumerate(titles):
        y = 140 + i * 180
        blocks += [block(title, x=120, y=y, width=450),
                   block("缩略图OCR文字", x=25, y=y, width=70),
                   block("7天价保采购无忧假一赔四7天无理由退换", x=120, y=y+70, width=500)]
        if price:
            blocks += [block("¥10.00", x=700, y=y, width=80), block("¥12.00", x=700, y=y+24, width=80)]
        if quantity:
            blocks.append(block("x2", x=750, y=y+48, width=30))
        if specs[i]:
            blocks.append(block(specs[i], x=120, y=y+40, width=250))
        if actions:
            blocks += [block("申请售后", x=300, y=y+100), block("加入购物车", x=120, y=y+100)]
    return OCRPage(0, tuple(blocks), page_size=(1250, 700), coordinate_space="ocr_top_left", rotation=0)


def test_cards_read_title_specs_quantity_without_sidebars_or_thumbnail():
    rows, names, verification = order_items((card_page(),))
    assert len(rows) == 1 and rows[0]["text"] == "DEMO-A 控制模块"
    assert rows[0]["spec"] == "型号：DEMO-A;24V" and rows[0]["quantity"] == "2"
    assert rows[0]["extraction_method"] == "order_card"
    assert rows[0]["source_fragments"] and rows[0]["spec_bbox"]
    assert verification["status"] == "SINGLE_SOURCE_AVAILABLE"
    assert all("缩略图" not in name and "价保" not in name and "收货" not in name for name in names)
    # Both pages' entry points use the same extraction; no filename inference.
    result = extract_payment_time(source(name="unrelated_filename.png"), (card_page(),))
    assert result.item_rows == rows and result.items == (rows[0]["text"],)


def test_cards_long_name_continuation_and_different_selected_specs():
    page = card_page(titles=("连接器套件长名称第一行", "连接器套件长名称第一行"), specs=("型号：A-10", "型号：A-20"))
    page = replace(page, blocks=page.blocks + (block("第二行原文保持", x=120, y=161, width=350),))
    rows, names, _ = order_items((page,))
    assert len(rows) == 2 and len(names) == 2
    assert rows[0]["text"] == "连接器套件长名称第一行 第二行原文保持"
    assert rows[0]["spec"] == "型号：A-10"
    assert rows[1]["spec"] == "型号：A-20"
    assert len({r["card_id"] for r in rows}) == 2


@pytest.mark.parametrize("case", ["quantity", "actions", "confidence", "price_confidence", "ellipsis"])
def test_uncertain_cards_never_silently_pass(case):
    page = card_page(quantity=case != "quantity", actions=case != "actions")
    if case == "confidence":
        page = replace(page, blocks=tuple(replace(b, confidence=.5) if b.normalized_text == "DEMO-A 控制模块" else b for b in page.blocks))
    if case == "price_confidence":
        page = replace(page, blocks=tuple(replace(b, confidence=.5) if b.normalized_text == "¥10.00" else b for b in page.blocks))
    if case == "ellipsis":
        page = replace(page, blocks=tuple(replace(b, text="控制模块长标题...", normalized_text="控制模块长标题...") if b.normalized_text == "DEMO-A 控制模块" else b for b in page.blocks))
    rows, _, verification = order_items((page,))
    assert rows and verification["status"] == "SUSPICIOUS"
    assert rows[0]["verification_warnings"]


def test_missing_price_cannot_invent_product():
    rows, _, verification = order_items((card_page(price=False),))
    assert not rows and verification["status"] == "SUSPICIOUS"
    assert any("归属不明确" in issue for issue in verification["diagnostics"])


def test_overlapping_title_fragments_require_review():
    page = card_page()
    page = replace(page, blocks=page.blocks + (block("另一段重叠名称", x=125, y=140, width=300),))
    rows, _, verification = order_items((page,))
    assert rows and verification["status"] == "SUSPICIOUS"
    assert any("归属不明确" in w for w in rows[0]["verification_warnings"])


def test_scale_and_internal_noise_words_do_not_change_title():
    page = card_page(titles=("售后服务按钮控制模块DEMO-A",), specs=("型号：A-10",))
    scaled = replace(page, blocks=tuple(replace(b, polygon=tuple((x*2, y*2) for x, y in b.polygon)) for b in page.blocks), page_size=(2500,1400))
    first, _, _ = order_items((page,))
    second, _, _ = order_items((scaled,))
    assert len(first) == len(second) == 1
    assert first[0]["text"] == second[0]["text"] == "售后服务按钮控制模块DEMO-A"
    assert first[0]["spec"] == second[0]["spec"]


def test_many_cards_multi_shop_and_page_kept_separate():
    a = card_page(titles=("规格A产品", "规格B产品"), specs=("型号：A", "型号：B"))
    b = replace(card_page(titles=("规格C产品",), specs=(None,)), page_index=1)
    rows, _, _ = order_items((a, b))
    assert len(rows) == 3 and [r["page_index"] for r in rows] == [0, 0, 1]
    shifted = tuple(replace(block, polygon=tuple((x, y+500) for x, y in block.polygon)) for block in b.blocks if block.normalized_text not in ("实付款", "¥100.00", "收货地址：测试路"))
    rows, _, _ = order_items((replace(a, blocks=a.blocks+shifted),))
    assert len(rows) == 3


def test_spec_anchor_uses_separate_bbox():
    rows, names, verification = order_items((card_page(),))
    document = Document("file", "hash", ["test.png"], "order", dict(items=[r["text"] for r in rows], item_rows=list(rows), normalized_items=list(names), item_verification=verification))
    anchors = problem_anchors(document)
    spec = next(a for a in anchors if "选购规格" in a.message)
    assert spec.bbox == tuple(rows[0]["spec_bbox"])
    assert spec.original == rows[0]["spec"] and spec.coordinate_space == "ocr_top_left"


def test_card_rule_upgrade_preserves_unaffected_reviews_and_reuses_ocr(fake_ocr, monkeypatch):
    from standalone import workflow
    options, calls = fake_ocr
    options = replace(options, auto_associate=False)
    for name in ("order.png", "invoice.pdf"):
        (options.input_dir / name).write_bytes(name.encode())
    before = run_standalone(options)
    confirm_documents(before, [d.file_id for d in before.documents])
    before.versions["payment"] = "payment-2.3.0"
    order = next(d for d in before.documents if d.kind == "order")
    order.detected["items"] = []
    order.overrides["items"] = ["人工修正保留"]
    before.rejected = [["manual-order", "manual-invoice"]]
    save_workspace(before)
    monkeypatch.setattr(workflow, "build_engine", lambda *_: pytest.fail("must reuse raw OCR"))
    after = run_standalone(options)
    assert len(calls) == 2
    assert after.document(order.file_id).overrides["items"] == ["人工修正保留"]
    assert next(d for d in after.documents if d.kind == "invoice").reviewed
    assert after.rejected == before.rejected
    assert after.document(order.file_id).history
