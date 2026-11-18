from collections import Counter
from dataclasses import asdict, replace

import pytest

from order_date.models import OCRPage
from order_date.cache_db import _page_from_json, _page_to_json
from payment_info.pdf_layout import LAYOUT_VERSION, make_blocks, visual_lines, layout_report_text
from payment_info.pdf_text import read_pdf_text
from payment_info.item_rows import extract_item_rows
from payment_info.item_verifier import verify_rows
from test_payment_info import block, invoice_page
from test_source_preview import make_pdf


def glyphs(text, x=20, y=150, start=0, page=0, loose=True):
    result = []
    for index, text_char in enumerate(text):
        # Mixed font ink extents on exactly the same baseline. Tight top order
        # differs by .026, but never determines visual reading order.
        top = y + (0 if index % 2 else .026)
        if text_char == "*":
            top += 4
        result.append(dict(id=f"P{page+1}-C{start+index}", index=start+index, text=text_char,
            bbox=[x+index*6, top, x+index*6+5.5, y+10-(index%3)*.2],
            loose_bbox=[x+index*6,y,x+index*6+6,y+12] if loose else None))
    return result


def native_page(lines, page=0, rotation=0, extra=()):
    base = invoice_page(items=(), page=page)
    all_glyphs = [g for text,x,y,start in lines for g in glyphs(text,x,y,start,page)]
    native = (*base.blocks, *make_blocks(all_glyphs,page), *extra)
    legacy = (*base.blocks, *make_blocks(all_glyphs,page,legacy=True), *extra)
    return OCRPage(page, native, (800,600), "pdf_top_left", rotation,
                   dict(rule_version=LAYOUT_VERSION, legacy_blocks=[asdict(b) for b in legacy]))


def test_same_line_tiny_top_difference_and_stars_do_not_reorder_characters():
    expected = "*材料*演示牌40P测试线"
    page = native_page([(expected,20,150,0), ("连接公对母20cm",20,176,100)],
                       extra=(block("SPEC-A",x=300,y=150),block("10.00",x=500,y=150)))
    rows, issues = extract_item_rows((page,), source_name="pdf_text")
    assert not issues and len(rows) == 1
    row = rows[0]
    assert row["text"] == expected + "\n连接公对母20cm"
    assert row["spec"] == "SPEC-A" and "SPEC-A" not in row["text"]
    repair = row["layout_repair"]
    assert repair["status"] in ("AUTO_REPAIRED", "UNCHANGED")
    assert Counter(g for f in repair["fragments"] for g in f["glyph_ids"]) == Counter(row["source_glyph_ids"])
    assert len(row["source_glyph_ids"]) == len(set(row["source_glyph_ids"]))
    assert "".join(f["text"] for f in repair["fragments"]) == "".join(row["text"].split())


def test_wrapped_products_and_specs_are_not_combined_across_rows_or_pages():
    page0 = native_page([("*材料*演示线",20,150,0), ("A型公对母",20,176,100),
                         ("*材料*演示线",20,220,200), ("B型母对母",20,246,300)],
                        extra=(block("MODEL-A",x=300,y=150),block("10.00",x=500,y=150),
                               block("MODEL-B",x=300,y=220),block("20.00",x=500,y=220)))
    page1 = native_page([("*材料*其他线",20,150,0)],page=1)
    rows, _ = extract_item_rows((page0,page1),source_name="pdf_text")
    assert len(rows) == 3
    assert "公对母" in rows[0]["text"] and "母对母" not in rows[0]["text"]
    assert "母对母" in rows[1]["text"] and rows[0]["spec"] == "MODEL-A" and rows[1]["spec"] == "MODEL-B"
    assert rows[2]["page_index"] == 1
    ids = [g for row in rows for g in row["source_glyph_ids"]]
    assert len(ids) == len(set(ids))


def test_ambiguous_vertical_membership_is_reported():
    items = [dict(box=[0,0,10,10]),dict(box=[20,12,30,22]),dict(box=[40,-10,50,50])]
    lines, ambiguous = visual_lines(items,lambda x:x["box"])
    assert len(lines) >= 2 and ambiguous


@pytest.mark.parametrize("problem", ["overlap", "column", "duplicate"])
def test_unsafe_layout_never_auto_applies_and_verification_requires_review(problem):
    raw = glyphs("*材料*测试器",20 if problem != "column" else 270,150)
    if problem == "overlap":
        raw[3]["bbox"][0] = raw[2]["bbox"][0]+1
        raw[3]["loose_bbox"][0] = raw[3]["bbox"][0]
    if problem == "duplicate":
        raw[1]["id"] = raw[0]["id"]
    base = invoice_page(items=())
    blocks = make_blocks(raw,0)
    page = OCRPage(0,(*base.blocks,*blocks),(800,600),"pdf_top_left",0,
        dict(legacy_blocks=[asdict(b) for b in (*base.blocks,*make_blocks(raw,0,legacy=True))]))
    rows, _ = extract_item_rows((page,),source_name="pdf_text")
    assert rows and any(row["layout_repair"]["status"] == "NEEDS_REVIEW" for row in rows)
    assert all(row["text"] == row["layout_repair"]["before_text"] for row in rows if row["layout_repair"]["status"] == "NEEDS_REVIEW")
    verified, _, state = verify_rows([],[],rows)
    assert state["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT")
    assert any("阅读顺序不明确" in text for row in verified for text in row["verification_warnings"])


@pytest.mark.parametrize("rotation", [0,90,180,270])
def test_real_pdf_glyphs_loose_boxes_duplicates_and_rotations(tmp_path,rotation):
    path = tmp_path / "synthetic.pdf"
    stream = b"BT /F1 14 Tf 20 200 Td (TYPE40P) Tj ET BT /F1 14 Tf 20 200 Td (TYPE40P) Tj ET BT /F1 14 Tf 20 180 Td (wire20cm) Tj ET"
    make_pdf(path,(rotation,),content=stream)
    pages = read_pdf_text(path)
    page = pages[0]
    # PDFium itself may already suppress exact overdraw before exposing glyphs.
    assert page.rotation == rotation and isinstance(page.layout_evidence["suppressed_duplicates"],list)
    glyph_set = [g for block in page.blocks for g in block.source_glyphs]
    assert len(glyph_set) == len(set(g["id"] for g in glyph_set))
    assert all(g["loose_bbox"] for g in glyph_set)
    assert "".join(b.text for b in page.blocks) == "TYPE40Pwire20cm"
    restored = _page_from_json(_page_to_json(page))
    assert restored.blocks[0].source_glyphs == page.blocks[0].source_glyphs
    assert restored.layout_evidence["rule_version"] == LAYOUT_VERSION


def test_layout_report_is_explicit_and_bounded():
    rows = [dict(page_index=0,layout_repair=dict(status="AUTO_REPAIRED",rule_version=LAYOUT_VERSION,
         before_text="B A",candidate_text="AB",reasons=["视觉同行按横坐标排序"]))]
    assert "已自动修复" in layout_report_text(rows) and "修复前：B A" in layout_report_text(rows)
    assert "需重新提取排序依据" in layout_report_text([{}])
    long_report = layout_report_text(rows*2000)
    assert len(long_report) <= 32000 and "完整逐行排序证据" in long_report


def test_layout_version_participates_in_field_cache_fingerprint(monkeypatch):
    from standalone import workflow
    previous = workflow.versions()
    assert previous["pdf_layout"] == LAYOUT_VERSION
    monkeypatch.setattr(workflow,"LAYOUT_VERSION","test-layout-upgrade")
    assert workflow.versions() != previous


def test_split_subtotal_is_not_a_product_but_product_substrings_survive():
    page = native_page([("*工具*小计器",20,150,0), ("小",60,300,100), ("计",110,300,101)],
                       extra=(block("10.00",x=500,y=150),block("10.00",x=500,y=300)))
    rows, _ = extract_item_rows((page,),source_name="pdf_text")
    assert len(rows) == 1 and "小计器" in rows[0]["text"]
