import json
from dataclasses import replace
from pathlib import Path

import pytest

from payment_info.extractor import extract_payment_time, extract_invoice
from payment_info.item_dictionary import import_dictionary, export_dictionary, load_dictionary, normalize_item, resource_fingerprint, validate_dictionary
from payment_info.item_rows import extract_item_rows
from payment_info.item_verifier import verify_rows, order_items
from payment_info.transaction_time import label_match
from standalone.models import Workspace
from standalone.review import create_group, edit_document, group_summary, linked_item_checks
from standalone.workflow import versions
from test_payment_info import block, invoice_page, order_page, source
from test_standalone import doc
from order_date.models import OCRPage


@pytest.mark.parametrize("label,kind", [("订购时间", "purchase"), ("订货日期", "purchase"), ("付款完成时间", "payment"),
                                       ("支付成功时间", "payment"), ("扣款时间", "payment"), ("付款 时间：", "payment")])
def test_time_synonyms_and_types(label, kind):
    result = extract_payment_time(source(), (order_page(label),))
    assert result.transaction_reference_time == "2026-08-16T12:34:56"
    assert result.transaction_time_type == kind
    assert result.time_match_method == "exact"
    assert bool(result.payment_time) == (kind == "payment")


def test_payment_wins_over_purchase_in_one_document():
    page = order_page("订购时间", "2026-08-15 12:34:56")
    page = replace(page, blocks=page.blocks + (block("付款时间", y=100), block("2026-08-16 11:22:33", x=130, y=100, width=230)))
    result = extract_payment_time(source(), (page,))
    assert result.transaction_time_type == "payment"
    assert result.transaction_reference_time == "2026-08-16T11:22:33"
    assert len(result.time_candidates) == 2


@pytest.mark.parametrize("label", ["付款时问", "支村时间", "订购时问"])
def test_single_character_fuzzy_time_needs_review(label):
    result = extract_payment_time(source(), (order_page(label),))
    assert result.transaction_reference_time is not None
    assert result.time_match_method == "fuzzy"
    assert result.payment_time is None
    assert result.field_status["transaction_reference_time"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("label", ["退款时间", "创建时间", "开票日期", "发货时间", "收货时间", "支付有礼", "付款方式", "预计付款时间", "最晚付款时间", "未付款时间"])
def test_other_labels_do_not_become_transaction_time(label):
    result = extract_payment_time(source(), (order_page(label),))
    assert result.transaction_reference_time is None


def test_fuzzy_needs_legal_date_and_purchase_precision_is_date_only():
    result = extract_payment_time(source(), (order_page("付款时问", "2026-02-30 12:34"),))
    assert result.transaction_reference_time is None
    result = extract_payment_time(source(), (order_page("订购时间", "2026-08-16"),))
    assert result.transaction_time_precision == "date"
    assert result.transaction_reference_time == "2026-08-16"
    assert result.field_status["transaction_reference_time"] == "AUTO_ACCEPTED"


def test_closest_other_row_owns_date_not_fuzzy_payment():
    page = OCRPage(0, (block("付款时问", y=0), block("创建时间", y=30), block("2026-08-16 12:34:56", x=130, y=30)))
    assert extract_payment_time(source(), (page,)).transaction_reference_time is None


def test_split_total_and_overlapping_first_invoice_line():
    page = invoice_page(items=())
    page = replace(page, blocks=tuple(b for b in page.blocks if b.normalized_text != "合计") +
                   (block("*电子元件*LED驱动芯片", x=20, y=118, width=240),
                    block("50.00", x=500, y=118), block("合", x=40, y=360, width=20), block("计", x=150, y=359, width=20)))
    result = extract_invoice(source("invoice"), (page,))
    assert result.items == ("*电子元件*LED驱动芯片",)
    assert result.normalized_items == ("LED驱动芯片",)
    assert not any(s in ("合", "计", "数量") for s in result.items)


def test_order_table_does_not_extract_quantity_header():
    page = OCRPage(0, (block("商品信息", x=30, y=100), block("数量", x=600, y=100),
                       block("单价", x=800, y=100), block("杜邦线40P", x=30, y=140, width=250),
                       block("3", x=600, y=140), block("商品总价", x=600, y=250)))
    rows, normalized, check = order_items((page,))
    assert [r["text"] for r in rows] == ["杜邦线40P"]
    assert "数量" not in normalized


def test_invoice_spec_not_accidentally_a_product_and_discount_kept():
    page = invoice_page(items=())
    page = replace(page, blocks=page.blocks + (block("*连接件*杜邦线", x=20, y=150, width=240),
                   block("DBX-G20", x=297, y=150, width=100), block("50.00", x=500, y=150),
                   block("*连接件*杜邦线", x=20, y=200, width=240), block("-1.00", x=500, y=200)))
    rows, _ = extract_item_rows((page,))
    assert len(rows) == 2
    assert rows[0]["text"] == "*连接件*杜邦线"
    assert rows[0]["spec"] == "DBX-G20"
    assert rows[1]["row_type"] == "discount"


def test_same_line_name_fragments_join_and_wrapped_names_preserved():
    page = invoice_page(items=())
    page = replace(page, blocks=page.blocks + (block("*电子元件*其他电子元件", x=20, y=150, width=130),
                   block("LED驱动芯片", x=160, y=150, width=120), block("50.00", x=500, y=150),
                   block("OC5221 型号", x=20, y=176, width=160)))
    rows, _ = extract_item_rows((page,))
    assert len(rows) == 1
    assert "LED驱动芯片" in rows[0]["text"] and "OC5221" in rows[0]["text"]


def row(text, source="ocr", **values):
    return dict(text=text, source=source, page_index=0, bbox=[0,0,200,20], row_type="product", confidence=.99, **values)


def test_pdf_and_ocr_are_independent_but_same_ocr_is_not():
    ocr = [row("*电子元件*电阻0603")]
    verified, names, check = verify_rows(ocr, [], [row("*电子元件*电阻0603", "pdf_text")])
    assert check["status"] == "MULTI_SOURCE_CONSISTENT"
    assert verified[0]["comparisons"][0]["source"] == "ocr"
    assert verify_rows(ocr, [])[2]["status"] == "SINGLE_SOURCE_AVAILABLE"


def test_name_conflicts_and_missing_lines_are_visible():
    _, _, check = verify_rows([row("电容100uF")], [], [row("电阻10K", "pdf_text")])
    assert check["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT")
    verified, _, check = verify_rows([], [], [row("LED驱动芯片", "pdf_text")])
    assert check["status"] == "SUSPICIOUS" and verified[0]["verification_warnings"]


def test_row_amount_validation_does_not_prove_name():
    verified, _, check = verify_rows([row("电阻", amount="10.00", tax="1.30")], [], total="11.30")
    assert check["status"] == "SINGLE_SOURCE_AVAILABLE"
    assert "不单独证明" in verified[0]["verification_evidence"][-1]
    assert verify_rows([row("电阻", amount="10.00", tax="1.30")], [], total="12.30")[2]["status"] == "SUSPICIOUS"


def test_dictionary_keeps_models_unknown_names_and_product_substrings():
    value, _, _ = normalize_item("*电子元件* TCAN3413  SOIC-8")
    assert value == "TCAN3413 SOIC-8"
    assert normalize_item("*配件*合计器")[0] == "合计器"
    assert normalize_item("未知品牌 XQ9911")[0] == "未知品牌 XQ9911"
    assert normalize_item("杜邦连接线 40P")[0] == "杜邦线 40P"


def test_model_dictionary_never_guesses_zero_letter_replacement():
    value, evidence, warnings = normalize_item("MOSFET A03401A")
    assert "A03401A" in value and warnings
    value, evidence, warnings = normalize_item("MOSFET A03401A", "MOSFET AO3401A")
    assert "AO3401A" in value
    assert any("独立来源" in proof for proof in evidence)


def test_dictionary_correction_requires_independent_support_for_models():
    dictionary = {"schema_version":1,"version":"test","entries":[],"corrections":[{"wrong":"S0T23","right":"SOT23","requires_evidence":False}]}
    value, _, suggestions = normalize_item("芯片 S0T23", dictionary=dictionary)
    assert "S0T23" in value and suggestions
    assert normalize_item("芯片 S0T23", "芯片 SOT23", dictionary)[0] == "芯片 SOT23"


def test_custom_dictionary_import_export_and_fingerprint(tmp_path, monkeypatch):
    from payment_info import item_dictionary as module
    target = tmp_path / "settings" / "custom.json"
    monkeypatch.setattr(module, "custom_dictionary_path", lambda: target)
    before = resource_fingerprint()
    custom = {"schema_version":1,"version":"my-1","entries":[{"standard":"试验线","aliases":["测试导线"],"category":"线材"}]}
    input_path = tmp_path / "custom-input.json"
    input_path.write_text(json.dumps(custom,ensure_ascii=False),encoding="utf-8")
    import_dictionary(input_path)
    assert target.is_file() and resource_fingerprint() != before
    assert versions()["resources"] == resource_fingerprint()
    output = tmp_path / "export.json"
    export_dictionary(output)
    assert any(e["standard"] == "试验线" for e in json.loads(output.read_text(encoding="utf-8"))["entries"])


def test_dictionary_conflicting_alias_rejected():
    with pytest.raises(ValueError, match="冲突"):
        validate_dictionary({"schema_version":1,"version":"x","entries":[{"standard":"甲","aliases":["X"]},{"standard":"乙","aliases":["X"]}]})


def test_schema_one_migration_preserves_manual_edits_and_invalidates_groups(tmp_path):
    root=tmp_path/"input"; root.mkdir()
    workspace=Workspace(str(root),str(tmp_path/"output"),str(tmp_path/"cache.sqlite3"))
    a=doc(workspace,"order.png","order"); b=doc(workspace,"invoice.pdf","invoice")
    group=create_group(workspace,[a.file_id,b.file_id])
    b.overrides={"items":["人工商品"]}
    old=workspace.payload(); old["schema_version"]=1
    restored=Workspace.from_payload(old)
    assert restored.schema_version == 2 and not restored.groups[0].confirmed
    assert restored.documents[1].overrides["items"] == ["人工商品"]
    assert restored.documents[0].values["transaction_time_type"] == "payment"


def test_manual_purchase_reference_does_not_become_payment(tmp_path):
    root=tmp_path/"input"; root.mkdir()
    workspace=Workspace(str(root),str(tmp_path/"out"),str(tmp_path/"cache.sqlite3"))
    a=doc(workspace,"order.png","order",payment_time=None)
    edit_document(workspace,a.file_id,{"transaction_reference_time":"2026-08-16","transaction_time_type":"purchase"})
    assert a.values["transaction_reference_time"] == "2026-08-16"
    assert a.values["payment_time"] is None
    assert a.values["transaction_time_precision"] == "date"


def test_cross_order_verification_requires_confirmed_link(tmp_path):
    root=tmp_path/"input"; root.mkdir()
    workspace=Workspace(str(root),str(tmp_path/"out"),str(tmp_path/"cache.sqlite3"))
    a=doc(workspace,"order.png","order",items=["芯片 TCAN3413"])
    b=doc(workspace,"invoice.pdf","invoice",items=["*电子元件*芯片 TCAN3412"])
    assert not linked_item_checks(workspace,b)
    group=create_group(workspace,[a.file_id,b.file_id])
    checks=linked_item_checks(workspace,b)
    assert checks[0]["status"] == "SOURCE_CONFLICT"
    assert group_summary(workspace,group)["item_checks"] == checks


def test_pdf_name_is_primary_even_when_ocr_text_is_longer():
    rows, names, verification = verify_rows([row("*电子元件*其他电子元件 LED驱动芯片")], [],
                                           [row("*电子元件*其他电子元件", "pdf_text", spec="LED驱动芯片")])
    assert rows[0]["text"] == "*电子元件*其他电子元件"
    assert rows[0]["source"] == "pdf_text"
    assert rows[0]["comparisons"][0]["source"] == "ocr"
    assert "LED驱动芯片" in names[0]  # Explicit PDF specification column is retained.
    assert verification["status"] == "MULTI_SOURCE_CONSISTENT"


def test_pdf_truncated_without_spec_is_kept_and_flagged():
    rows, names, check = verify_rows([row("电阻薄膜贴片0603")], [], [row("电阻", "pdf_text")])
    assert rows[0]["text"] == "电阻" and rows[0]["source"] == "pdf_text"
    assert names == ("电阻",)
    assert check["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT")


def test_ocr_cannot_correct_a_pdf_model():
    rows, names, check = verify_rows([row("MOSFET AO3401A")], [], [row("MOSFET A03401A", "pdf_text")])
    assert "A03401A" in names[0] and "AO3401A" not in names[0]
    assert rows[0]["comparisons"][0]["text"] == "MOSFET AO3401A"
    assert check["primary_source"] == "pdf_text" and check["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT")


def test_hybrid_pdf_keeps_ocr_only_page_as_review_candidate():
    rows, _, check = verify_rows([row("电阻"), {**row("电容"), "page_index": 1}], [], [row("电阻", "pdf_text")])
    assert [(r["source"], r["page_index"]) for r in rows] == [("pdf_text", 0), ("ocr", 1)]
    assert rows[1]["verification_warnings"] and check["status"] == "SUSPICIOUS"


def test_invoice_pdf_amount_number_and_name_have_priority(monkeypatch):
    from decimal import Decimal
    from payment_info import pdf_text
    native = invoice_page(items=("*电子元件*PDF电阻",))
    ocr = invoice_page(items=("*电子元件*OCR电容",))
    ocr = replace(ocr, blocks=tuple(replace(b, text=b.text.replace("113.00", "118.00").replace("12345678", "87654321"),
        normalized_text=b.normalized_text.replace("113.00", "118.00").replace("12345678", "87654321")) for b in ocr.blocks))
    monkeypatch.setattr(pdf_text, "read_pdf_text", lambda _: (native,))
    result = extract_invoice(source("invoice"), (ocr,))
    assert result.invoice_amount == Decimal("113.00") and result.invoice_number == "12345678"
    assert result.items == ("*电子元件*PDF电阻",)
    assert result.field_sources["invoice_amount"] == "pdf_text"
    assert result.field_comparisons["invoice_amount"]["ocr"] == ["118.00"]
    assert result.status == "NEEDS_REVIEW"
    assert any("价税合计不一致" in message for message in result.review_reasons)


def test_pdf_ambiguous_amount_cannot_be_resolved_by_ocr(monkeypatch):
    from payment_info import pdf_text
    native = invoice_page()
    native = replace(native, blocks=native.blocks + (block("价税合计（小写）￥118.00", y=550),))
    monkeypatch.setattr(pdf_text, "read_pdf_text", lambda _: (native,))
    result = extract_invoice(source("invoice"), (invoice_page(),))
    assert result.invoice_amount is None and result.field_sources["invoice_amount"] == "pdf_text"


def test_pdf_missing_amount_uses_flagged_ocr_candidate(monkeypatch):
    from payment_info import pdf_text
    native = invoice_page()
    native = replace(native, blocks=tuple(b for b in native.blocks if "价税合计" not in b.text and "113.00" not in b.text))
    monkeypatch.setattr(pdf_text, "read_pdf_text", lambda _: (native,))
    result = extract_invoice(source("invoice"), (invoice_page(),))
    assert result.invoice_amount is not None and result.field_sources["invoice_amount"] == "ocr"
    assert result.field_status["invoice_amount"] == "NEEDS_REVIEW"


def test_standalone_pdf_metadata_wins_and_ocr_empty_still_extracts(monkeypatch):
    from standalone import extractor as module
    native = invoice_page()
    native = replace(native, blocks=native.blocks + (block("销售方名称：PDF公司", y=600, width=300),
                                                    block("开票日期：2026-08-17", y=650, width=300)))
    ocr = replace(native, blocks=tuple(replace(b, text=b.text.replace("PDF公司", "OCR公司").replace("2026-08-17", "2026-08-18"),
        normalized_text=b.normalized_text.replace("PDF公司", "OCR公司").replace("2026-08-17", "2026-08-18")) for b in native.blocks))
    monkeypatch.setattr(module, "read_pdf_text", lambda _: (native,))
    result = module.classify_and_extract(source("invoice"), (ocr,))
    assert result["detected"]["seller"] == "PDF公司"
    assert result["detected"]["invoice_date"] == "2026-08-17"
    assert result["field_status"]["seller"] == "NEEDS_REVIEW"
    no_ocr = module.classify_and_extract(source("invoice"), ())
    assert no_ocr["kind"] == "invoice" and no_ocr["detected"]["invoice_amount"] == "113.00"


def test_manual_amount_keeps_priority_over_new_pdf_detection():
    from standalone.models import Document
    document = Document("F-demo", "hash", [], "invoice",
        detected={"invoice_amount": "113.00", "field_sources": {"invoice_amount": "pdf_text"}},
        overrides={"invoice_amount": "112.00"})
    assert document.values["invoice_amount"] == "112.00"
    assert document.values["field_sources"]["invoice_amount"] == "manual"
    assert document.detected["field_sources"]["invoice_amount"] == "pdf_text"


def test_region_retry_is_separately_cached_and_not_independent(tmp_path, monkeypatch):
    from PIL import Image
    from standalone import region_ocr
    from order_date.hashing import sha256_path
    root=tmp_path/"input"; root.mkdir()
    workspace=Workspace(str(root),str(tmp_path/"out"),str(tmp_path/"cache.sqlite3"))
    document=doc(workspace,"order.png","order")
    Image.new("RGB", (400,300), "white").save(document.paths[0])
    document.file_hash=sha256_path(Path(document.paths[0]))
    document.detected["item_rows"]=[row("杜邦线", bbox_unused=None)]
    document.detected["item_rows"][0]["bbox"]=[20,30,300,80]
    calls=[]
    class Engine:
        def predict(self, path):
            calls.append(path)
            return (OCRPage(0,(block("杜邦线40P"),)),)
    monkeypatch.setattr(region_ocr,"build_engine",lambda *_:Engine())
    monkeypatch.setattr(region_ocr,"fingerprint_without_loading_engine",lambda _:"fake-engine")
    first=region_ocr.recheck_item_region(workspace, document.file_id)
    second=region_ocr.recheck_item_region(workspace, document.file_id)
    assert first==second and len(calls)==1
    assert first["source"]=="ocr_region_retry" and "不算独立来源" in first["evidence"]
    assert len(document.detected["regional_ocr_checks"])==1


def test_aggregate_purchase_reference_keeps_legacy_payment_empty():
    from payment_info.aggregator import aggregate_payments
    order=extract_payment_time(source(),(order_page("订购时间"),))
    invoice=extract_invoice(source("invoice",file_hash="other"),(invoice_page(),))
    result=aggregate_payments(["BX1"],(order,invoice))[0]
    assert result.transaction_reference_time=="2026-08-16T12:34:56"
    assert result.transaction_time_type=="purchase"
    assert result.payment_time is None
    assert result.transaction_time_precision=="second"
