from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher

from .item_dictionary import key, load_dictionary, normalize_item
from .item_rows import extract_item_rows
from .pdf_text import read_pdf_text


LABELS = {"MULTI_SOURCE_CONSISTENT": "多来源一致", "SINGLE_SOURCE_AVAILABLE": "单来源可用",
          "SUSPICIOUS": "存在疑点", "SOURCE_CONFLICT": "来源冲突"}
SEVERITY = {"MULTI_SOURCE_CONSISTENT": 0, "SINGLE_SOURCE_AVAILABLE": 1, "SUSPICIOUS": 2, "SOURCE_CONFLICT": 3}


def _content(text):
    return key(re.sub(r"^\*[^*]+\*", "", text))


def _row_content(row):
    # Native PDFs often place the model in its own specification column while
    # OCR joins it into the name. Compare both fields without rewriting either.
    name, spec = _content(row["text"]), _content(row.get("spec") or "")
    return name + (spec if spec and spec not in name else "")


def verify_rows(ocr_rows, issues, native_rows=None, total=None):
    dictionary = load_dictionary()
    native_rows = native_rows or []
    native_page_ids = {row["page_index"] for row in native_rows}
    selected = native_rows + [row for row in ocr_rows if row["page_index"] not in native_page_ids]
    selected.sort(key=lambda row: row["page_index"])
    verified, used_ocr = [], set()
    diagnostics = list(issues)
    for index, row in enumerate(selected):
        comparisons, evidence, warnings = [], [], list(row.get("extraction_warnings", []))
        if row.get("extraction_method") == "order_card":
            evidence.append("按订单商品卡片位置提取标题与选购规格；单一OCR来源，不代表多来源一致")
        state = "SINGLE_SOURCE_AVAILABLE"
        layout = row.get("layout_repair") or {}
        if layout.get("status") == "NEEDS_REVIEW":
            warnings.extend(["PDF商品阅读顺序不明确，未自动采用排序建议", *layout.get("reasons", [])])
        elif layout.get("status") == "AUTO_REPAIRED":
            evidence.append("PDF阅读顺序已按几何位置自动修复；不代表名称已核验通过")
        if row.get("source") == "pdf_text":
            evidence.append("以PDF文本层为准；OCR仅作核验，不替换票面原文或型号")
            pool = [(i, candidate) for i, candidate in enumerate(ocr_rows) if i not in used_ocr and candidate["page_index"] == row["page_index"]
                    and abs(candidate.get("table_position", 0) - row.get("table_position", 0)) <= .15]
            if pool:
                i, candidate = max(pool, key=lambda p: SequenceMatcher(None, _row_content(p[1]), _row_content(row)).ratio())
                ratio = SequenceMatcher(None, _row_content(candidate), _row_content(row)).ratio()
                if ratio >= .35:
                    used_ocr.add(i)
                    comparisons.append({key: candidate.get(key) for key in ("source", "text", "bbox", "page_index", "page_size", "coordinate_space", "rotation")})
                    if _row_content(candidate) == _row_content(row):
                        state = "MULTI_SOURCE_CONSISTENT"
                        evidence.append("PDF文本层与OCR商品名称一致")
                    elif ratio >= .8:
                        state = "SUSPICIOUS"
                        warnings.append("PDF文本层与OCR存在字符或完整性差异")
                    else:
                        state = "SOURCE_CONFLICT"
                        warnings.append("PDF文本层与OCR商品名称冲突")
                    if _row_content(row) in _row_content(candidate) and len(_row_content(row)) < len(_row_content(candidate)):
                        warnings.append("PDF文本层与OCR长度不同，保留PDF原文，请核对分列、换行或OCR多识别文字")
                else:
                    comparisons.append({key: candidate.get(key) for key in ("source", "text", "bbox", "page_index", "page_size", "coordinate_space", "rotation")})
                    state = "SUSPICIOUS"
                    warnings.append("PDF商品行缺少同位置OCR对应证据")
            else:
                state = "SUSPICIOUS"
                warnings.append("PDF商品行在OCR中缺失")
        else:
            used_ocr.update(i for i, candidate in enumerate(ocr_rows) if candidate is row)
            if native_rows:
                warnings.append("本页无可用PDF商品行，采用OCR候选，请核对原件")
        # OCR may flag a PDF model, but cannot authorize changing it.
        independent = "" if row.get("source") == "pdf_text" else " ".join(c["text"] for c in comparisons)
        normalized, lexicon_evidence, lexicon_suggestions = normalize_item(row["text"], independent, dictionary)
        spec = row.get("spec")
        if spec and key(spec) not in key(normalized):
            normalized += " " + spec
            evidence.append(("保留订单选购规格：" if row.get("extraction_method") == "order_card" else "保留票面规格型号列：") + spec)
        if row.get("confidence", 1) < .85:
            warnings.append("商品名OCR置信度不足")
        if lexicon_suggestions:
            warnings.extend(lexicon_suggestions)
        if any(ord(c) in (0xFFFD, 0xFFFE, 0xFFFF) or (ord(c) < 32 and c not in "\t\r\n") for c in row["text"]):
            warnings.append("原始文本包含不可用字符，保留原文并核对PDF可见内容")
        if len(_content(normalized)) < 2:
            warnings.append("商品名称过短，疑似残片")
        if re.search(r"详见.*清单", normalized):
            warnings.append("票面仅注明详见清单")
        if row.get("quantity") and row.get("unit_price") and row.get("amount") and row.get("row_type") != "discount":
            expected = (Decimal(row["quantity"]) * Decimal(row["unit_price"])).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            if abs(expected - Decimal(row["amount"])) > Decimal(".02"):
                warnings.append("数量×单价与该行金额不一致")
        if warnings and SEVERITY[state] < 2:
            state = "SUSPICIOUS"
        verified.append({**row, "normalized_name": normalized, "verification_status": state,
                         "verification_label": LABELS[state], "comparisons": comparisons,
                         "verification_evidence": evidence + lexicon_evidence, "verification_warnings": warnings})
    if native_rows and len(used_ocr) != len(ocr_rows):
        diagnostics.append("存在未能与PDF文本层对齐的OCR商品行")
    if not verified:
        diagnostics.append("商品名称缺失，需核对原始票据")
    if total is not None and verified and all(r.get("amount") is not None and r.get("tax") is not None for r in verified):
        calculated = sum((Decimal(r["amount"]) + Decimal(r["tax"]) for r in verified), Decimal("0"))
        if abs(calculated - Decimal(total)) > Decimal(".02"):
            diagnostics.append("项目金额与税额合计不等于价税合计，可能有漏行")
        else:
            for row in verified:
                row["verification_evidence"].append("项目金额与税额合计吻合（不单独证明名称正确）")
    state = max((r["verification_status"] for r in verified), key=lambda s: SEVERITY[s], default="SUSPICIOUS")
    if diagnostics and SEVERITY[state] < 2:
        state = "SUSPICIOUS"
    normalized = tuple(dict.fromkeys(r["normalized_name"] for r in verified if r["row_type"] != "discount"))
    return tuple(verified), normalized, dict(status=state, label=LABELS[state],
                                           diagnostics=list(dict.fromkeys(diagnostics)),
                                           sources=["pdf_text", "ocr"] if native_rows else ["ocr"],
                                           primary_source="pdf_text" if native_rows else "ocr",
                                           dictionary_version=dictionary["version"])


def invoice_items(source, pages, total=None, native_pages=None):
    ocr_rows, issues = extract_item_rows(pages)
    native = read_pdf_text(source.path) if native_pages is None else native_pages
    native_rows, native_issues = extract_item_rows(native, source_name="pdf_text") if native else ([], [])
    # Explicit native layout can recover a missing OCR row; the discrepancy remains visible.
    diagnostics = native_issues if native_rows else issues
    if any(p.blocks for p in native) and not native_rows:
        diagnostics = [*diagnostics, "PDF文本层未提取到商品行，OCR仅作为回退候选，请核对原件"]
    return verify_rows(ocr_rows, diagnostics, native_rows, total)


def order_items(pages):
    rows, issues = extract_item_rows(pages, "order")
    if not rows:
        from .extractor import bounds
        rows = []
        for page in pages:
            for block in page.blocks:
                match = re.match(r"^(商品名称|商品信息|服务内容)\s*[:：]\s*(.+)$", block.normalized_text)
                if match and match[2].strip() not in ("数量", "单价", "金额"):
                    rows.append(dict(text=match[2].strip(), page_index=page.page_index, bbox=list(bounds(block)),
                                     page_size=page.page_size, coordinate_space=page.coordinate_space, rotation=page.rotation,
                                     row_type="product", source="ocr", confidence=block.confidence))
        issues = [] if rows else ["未提取到可信订单商品名称"]
    covered = {row["page_index"] for row in rows}
    from .order_cards import extract_order_cards
    cards, card_issues = extract_order_cards(tuple(page for page in pages if page.page_index not in covered))
    if cards:
        rows.extend(cards)
        issues = [issue for issue in issues if issue not in ("未提取到可信订单商品名称", "未提取到可信商品行")]
    issues.extend(card_issues)
    return verify_rows(rows, issues)
