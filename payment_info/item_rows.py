from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


NAME_HEADERS = ("项目名称", "货物或应税劳务、服务名称", "货物或应税劳务服务名称", "货物或应税劳务", "服务名称", "商品信息", "商品名称")
COLUMNS = {"spec": ("规格型号", "规格"), "unit": ("单位",), "quantity": ("数量",), "unit_price": ("单价",),
           "amount": ("金额", "小计"), "tax_rate": ("税率/征收率", "税率", "征收率"), "tax": ("税额",)}
HEADER_WORDS = set(NAME_HEADERS) | {s for v in COLUMNS.values() for s in v} | {"操作"}


def extract_item_rows(pages, kind="invoice", source_name="ocr"):
    from .extractor import bounds, compact, _money
    from .item_dictionary import load_dictionary, key as dictionary_key
    excluded = load_dictionary().get("excluded", {})
    header_exclusions = {dictionary_key(s) for s in excluded.get("headers", [])} | {dictionary_key(s) for s in HEADER_WORDS}
    summary_exclusions = {dictionary_key(s) for s in excluded.get("summary", [])}
    rows, issues = [], []
    for page in pages:
        blocks = page.blocks
        native_layout = source_name == "pdf_text" and page.layout_evidence is not None
        legacy_rows = []
        if native_layout:
            from dataclasses import replace
            from order_date.models import OCRTextBlock
            legacy_blocks = tuple(OCRTextBlock(**block) for block in page.layout_evidence.get("legacy_blocks", []))
            legacy_page = replace(page, blocks=legacy_blocks, layout_evidence=None)
            legacy_rows, _ = extract_item_rows((legacy_page,), kind, "pdf_legacy")
        headers = [b for b in blocks if compact(b.normalized_text) in NAME_HEADERS]
        for header in headers:
            hx1, hy1, hx2, hy2 = bounds(header)
            h = max(1, hy2 - hy1)
            header_center = (hy1 + hy2) / 2
            columns = {}
            for key, labels in COLUMNS.items():
                found = [b for b in blocks if compact(b.normalized_text) in labels and bounds(b)[0] > hx2 and
                         abs((bounds(b)[1] + bounds(b)[3]) / 2 - header_center) <= h]
                if found:
                    columns[key] = min(found, key=lambda b: bounds(b)[0])
            if not columns:
                issues.append("项目表格列边界不明确")
                continue
            first_column = min(bounds(b)[0] for b in columns.values()) - h * .5
            body = [b for b in blocks if (bounds(b)[1] + bounds(b)[3]) / 2 > header_center + h * .45]
            # Detect split total labels geometrically; do not treat product substrings as totals.
            stops = []
            for b in body:
                text = compact(b.normalized_text).strip(":：")
                if text in ("合计", "小计", "备注", "实付款", "商品总价", "运费") or text.startswith("价税合计") or (dictionary_key(text) in summary_exclusions and len(text) >= 2):
                    stops.append(bounds(b)[1])
                if text in ("合", "小"):
                    same_row = [other for other in body if compact(other.normalized_text) == "计" and
                                abs(bounds(other)[1] - bounds(b)[1]) <= h * .7 and 0 < bounds(other)[0] - bounds(b)[0] < h * 12]
                    other_name_text = [other for other in body if other is not b and other not in same_row and
                        bounds(other)[0] < first_column and abs((bounds(other)[1]+bounds(other)[3]-bounds(b)[1]-bounds(b)[3])/2) <= h*.7 and
                        re.search(r"[A-Za-z\u4e00-\u9fff]",other.normalized_text)]
                    if same_row and not other_name_text:
                        stops.append(min(bounds(b)[1], *(bounds(other)[1] for other in same_row)))
            bottom = min(stops) if stops else None
            if bottom is None:
                # A later labelled field can terminate an order's product area.
                stops = [bounds(b)[1] for b in body if re.search(r"^(订单编号|订单号|实付款|支付金额|付款时间|订购时间)[:：]?", compact(b.normalized_text))]
                bottom = min(stops) if stops else max((bounds(b)[3] for b in blocks), default=hy2)
                issues.append("商品区域缺少明确结束标记")
            name_blocks = [b for b in body if bounds(b)[1] < bottom - h * .2 and bounds(b)[0] < first_column and
                           not (dictionary_key(b.normalized_text) in header_exclusions and bounds(b)[1] <= hy2 + h * 1.2) and
                           not (dictionary_key(b.normalized_text) in summary_exclusions and bounds(b)[1] >= bottom - h * 1.2) and
                           (native_layout or re.search(r"[A-Za-z\u4e00-\u9fff]", b.normalized_text))]
            sorted_names = sorted(name_blocks, key=lambda b: (bounds(b)[1], bounds(b)[0]))
            if native_layout:
                from .pdf_layout import ordered_block_lines
                name_lines, _ = ordered_block_lines(name_blocks)
                sorted_names = [b for line in name_lines for b in line]
            groups = []
            for b in sorted_names:
                text = b.normalized_text.strip()
                if groups and abs((bounds(b)[1] + bounds(b)[3] - bounds(groups[-1][-1])[1] - bounds(groups[-1][-1])[3]) / 2) <= h * .45:
                    groups[-1].append(b)
                    continue
                same_line_values = [other for other in body if bounds(other)[0] >= first_column and
                                    abs((bounds(other)[1] + bounds(other)[3] - bounds(b)[1] - bounds(b)[3]) / 2) <= h * .65 and
                                    re.search(r"\d", other.normalized_text)]
                is_new = text.startswith("*") or bool(same_line_values)
                if groups and not is_new and bounds(b)[1] - max(bounds(x)[3] for x in groups[-1]) <= h * 1.8:
                    groups[-1].append(b)
                else:
                    groups.append([b])
            sorted_columns = sorted(columns.items(), key=lambda pair: bounds(pair[1])[0])
            for group in groups:
                anchor = group[0]
                ay = (bounds(anchor)[1] + bounds(anchor)[3]) / 2
                text = " ".join(b.normalized_text.strip() for b in group)
                layout_repair = None
                if native_layout:
                    from .pdf_layout import repair_evidence
                    layout_repair = repair_evidence(group, page, first_column, legacy_rows)
                    text = layout_repair["after_text"]
                data = {}
                for index, (key, col) in enumerate(sorted_columns):
                    cx = (bounds(col)[0] + bounds(col)[2]) / 2
                    previous_center = (bounds(sorted_columns[index - 1][1])[0] + bounds(sorted_columns[index - 1][1])[2]) / 2 if index else first_column
                    next_center = (bounds(sorted_columns[index + 1][1])[0] + bounds(sorted_columns[index + 1][1])[2]) / 2 if index + 1 < len(sorted_columns) else cx + h * 12
                    left = (previous_center + cx) / 2 if index else first_column
                    right = (next_center + cx) / 2
                    matches = [b for b in body if b not in group and left <= (bounds(b)[0] + bounds(b)[2]) / 2 < right and
                               abs((bounds(b)[1] + bounds(b)[3]) / 2 - ay) <= h * .7 and bounds(b)[1] < bottom]
                    value = " ".join(b.normalized_text for b in sorted(matches, key=lambda b: bounds(b)[0]))
                    if key == "spec":
                        data[key] = value or None
                    elif key != "tax_rate" and key != "unit":
                        values = _money(value) if key in ("amount", "tax") else _numbers(value)
                        data[key] = str(values[0]) if len(values) == 1 else None
                row_type = "fee" if "价外费用" in text else "discount" if data.get("amount") and Decimal(data["amount"]) < 0 else "product"
                x1, y1 = min(bounds(b)[0] for b in group), min(bounds(b)[1] for b in group)
                x2, y2 = max(bounds(b)[2] for b in group), max(bounds(b)[3] for b in group)
                rows.append(dict(text=text, page_index=page.page_index, bbox=[x1, y1, x2, y2],
                                 page_size=page.page_size, coordinate_space=page.coordinate_space, rotation=page.rotation,
                                 source_glyph_ids=[g["id"] for b in group for g in b.source_glyphs],
                                 layout_repair=layout_repair,
                                 table_position=(ay - header_center) / max(h, bottom - header_center),
                                 row_type=row_type, source=source_name, confidence=min(b.confidence for b in group), **data))
    if source_name == "pdf_text":
        from collections import Counter
        ownership = Counter((r["page_index"], glyph) for r in rows for glyph in r.get("source_glyph_ids", []))
        for row in rows:
            if row.get("layout_repair") and any(ownership[row["page_index"], glyph] > 1 for glyph in row["source_glyph_ids"]):
                repair = row["layout_repair"]
                repair["status"] = "NEEDS_REVIEW"
                repair["reasons"].append("源字符被多个商品行共享，需人工核对")
                repair["after_text"] = repair["before_text"]
                row["text"] = repair["before_text"]
    if not rows:
        issues.append("未提取到可信商品行")
    return rows, list(dict.fromkeys(issues))


def _numbers(text):
    try:
        return [Decimal(text.strip())] if text.strip() else []
    except InvalidOperation:
        return []
