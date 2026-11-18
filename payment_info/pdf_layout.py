"""Geometry-only reading order. Glyph identities, not OCR text, justify repairs."""
from __future__ import annotations

from collections import Counter
from statistics import median

from order_date.models import OCRTextBlock

LAYOUT_VERSION = "pdf-layout-1"


def layout_report_text(rows):
    labels = {"AUTO_REPAIRED":"已自动修复", "NEEDS_REVIEW":"建议人工核对", "UNCHANGED":"顺序正常"}
    entries = []
    for index, row in enumerate(rows, 1):
        repair = row.get("layout_repair") or {}
        entry = f"项目{index} / 第{row.get('page_index',0)+1}页：" + labels.get(repair.get("status"), "需重新提取排序依据")
        if repair:
            entry += "\n规则：" + repair.get("rule_version", "")
            if repair.get("status") != "UNCHANGED":
                entry += "\n修复前：" + repair.get("before_text", "") + "\n建议：" + repair.get("candidate_text", "")
            entry += "\n依据：" + "；".join(repair.get("reasons", []))
        entries.append(entry)
    text = "\n\n".join(entries)
    return text if len(text) <= 32000 else text[:31900] + "\n（依据过长，完整逐行排序证据见同批识别结果JSON。）"


def block_box(block):
    points = block.polygon
    return min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)


def union(boxes):
    boxes = list(boxes)
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def visual_lines(items, get_box):
    """No transitive chaining: every member must agree with the line median."""
    lines, ambiguous = [], set()
    for item in sorted(items, key=lambda x: ((get_box(x)[1]+get_box(x)[3])/2, get_box(x)[0])):
        box = get_box(item)
        center, height = (box[1]+box[3])/2, max(.01, box[3]-box[1])
        fits = []
        for index, line in enumerate(lines):
            boxes = [get_box(member) for member in line]
            top, bottom = median(b[1] for b in boxes), median(b[3] for b in boxes)
            line_height = max(.01, bottom-top)
            overlap = max(0, min(bottom, box[3])-max(top, box[1]))
            if overlap/min(height, line_height) >= .65 and abs(center-(top+bottom)/2) <= .35*max(height, line_height):
                fits.append(index)
        if len(fits) > 1:
            ambiguous.add(id(item))
            for index in fits:
                ambiguous.update(id(member) for member in lines[index])
        if fits:
            lines[min(fits, key=lambda i: abs(center-median((get_box(x)[1]+get_box(x)[3])/2 for x in lines[i])))].append(item)
        else:
            lines.append([item])
    lines.sort(key=lambda line: median((get_box(x)[1]+get_box(x)[3])/2 for x in line))
    return [sorted(line, key=lambda x: (get_box(x)[0], get_box(x)[2])) for line in lines], ambiguous


def _make_block(glyphs, page_index, issues=()):
    x1,y1,x2,y2 = union(g["bbox"] for g in glyphs)
    text = "".join(g["text"] for g in glyphs)
    return OCRTextBlock(text, text, 1., ((x1,y1),(x2,y1),(x2,y2),(x1,y2)), page_index,
                        tuple(glyphs), tuple(issues))


def make_blocks(glyphs, page_index, legacy=False):
    if legacy:
        # Preserve the former parser's result as audit evidence, never as a
        # source of characters for the new algorithm.
        lines = []
        for glyph in sorted(glyphs, key=lambda g: (g["bbox"][3], g["bbox"][0])):
            box = glyph["bbox"]
            match = next((line for line in reversed(lines[-4:]) if abs(line[0]-box[3]) <= max(2.5,(box[3]-box[1])*.4)), None)
            if match is None:
                lines.append([box[3], [glyph]])
            else:
                match[1].append(glyph)
        lines = [sorted(line, key=lambda g:g["bbox"][0]) for _,line in lines]
        ambiguous = set()
    else:
        lines, ambiguous = visual_lines(glyphs, lambda g:g.get("loose_bbox") or g["bbox"])
    blocks = []
    for line in lines:
        groups = []
        line_height = median((g.get("loose_bbox") or g["bbox"])[3]-(g.get("loose_bbox") or g["bbox"])[1] for g in line)
        for glyph in line:
            gap = glyph["bbox"][0]-groups[-1][-1]["bbox"][2] if groups else 0
            threshold = max(3, (glyph["bbox"][3]-glyph["bbox"][1])*.8) if legacy else max(2, line_height*.9)
            if not groups or gap > threshold:
                groups.append([glyph])
            else:
                groups[-1].append(glyph)
        for group in groups:
            issues = ["字符可能归属多个视觉行"] if any(id(g) in ambiguous for g in group) else []
            if not legacy and any(not g.get("loose_bbox") for g in group):
                issues.append("缺少可靠宽松字框")
            for left, right in zip(group, group[1:]):
                if right["bbox"][0] < left["bbox"][2] - min(left["bbox"][2]-left["bbox"][0],right["bbox"][2]-right["bbox"][0])*.3:
                    issues.append("源字符横向重叠，阅读顺序需核对")
            blocks.append(_make_block(group, page_index, issues if not legacy else ()))
        # Recover deliberately spaced column labels, without combining columns.
        from .item_rows import HEADER_WORDS
        combined = "".join(g["text"] for g in line)
        matched = [word for word in HEADER_WORDS if word in combined]
        if len(matched) >= 2:
            for word in sorted(matched, key=len, reverse=True):
                if any(block.text == word for block in blocks):
                    continue
                start = combined.find(word)
                selected = line[start:start+len(word)]
                if len(selected) == len(word):
                    blocks.append(_make_block(selected,page_index))
    return tuple(sorted(blocks, key=lambda b:(block_box(b)[1],block_box(b)[0])))


def ordered_block_lines(blocks):
    def box(block):
        return union(g.get("loose_bbox") or g["bbox"] for g in block.source_glyphs) if block.source_glyphs else block_box(block)
    return visual_lines(blocks, box)


def repair_evidence(group, page, column_right, legacy_rows):
    glyphs = [g for block in group for g in block.source_glyphs]
    glyph_ids = [g["id"] for g in glyphs]
    fragments, warnings = [], []
    for block in group:
        warnings.extend(block.layout_issues)
        if block_box(block)[2] > column_right:
            warnings.append("商品片段跨越名称列边界")
    if not glyph_ids or len(glyph_ids) != len(set(glyph_ids)):
        warnings.append("源字符缺失或被重复归属")
    owners = {}
    for index, block in enumerate((page.layout_evidence or {}).get("legacy_blocks", [])):
        for glyph in block.get("source_glyphs", []):
            owners.setdefault(glyph["id"], []).append(index)
    lines, ambiguous = visual_lines(glyphs, lambda g:g.get("loose_bbox") or g["bbox"])
    if ambiguous:
        warnings.append("字符可能归属多个视觉行")
    # Split old fragments at interleaving glyphs (for example tax-class '*').
    # This exposes a faithful permutation without moving a fragment which
    # contains characters on both sides of another fragment.
    for line in lines:
        runs = []
        for glyph in line:
            owner = owners.get(glyph["id"], [])
            if len(owner) != 1:
                warnings.append("原片段与源字符无法唯一对应")
            owner = owner[0] if owner else -1
            if runs and runs[-1][0] == owner:
                runs[-1][1].append(glyph)
            else:
                runs.append((owner, [glyph]))
        for owner, run in runs:
            fragments.append(dict(fragment_id=f"P{page.page_index+1}-{min(g['index'] for g in run)}",
                text="".join(g["text"] for g in run), bbox=list(union(g["bbox"] for g in run)),
                glyph_ids=[g["id"] for g in run], original_rank=owner, page_index=page.page_index,
                page_size=page.page_size, coordinate_space=page.coordinate_space, rotation=page.rotation, source="pdf_text"))
    original = []
    for row in legacy_rows:
        if set(glyph_ids).intersection(row.get("source_glyph_ids", [])):
            original.append(row["text"])
    before = "\n".join(original) if original else " ".join(b.text for b in group)
    candidate = "\n".join("".join(g["text"] for g in line) for line in lines)
    if Counter(c for b in group for c in b.text if not c.isspace()) != Counter(c for c in candidate if not c.isspace()):
        warnings.append("重排前后字符集合不一致")
    changed = "".join(before.split()) != "".join(candidate.split())
    status = "NEEDS_REVIEW" if warnings else "AUTO_REPAIRED" if changed else "UNCHANGED"
    evidence = dict(rule_version=LAYOUT_VERSION, status=status, before_text=before, candidate_text=candidate,
        after_text=candidate if not warnings else before,
        original_order=[f["fragment_id"] for f in sorted(fragments, key=lambda f:(f["original_rank"],f["bbox"][0]))],
        proposed_order=[f["fragment_id"] for f in fragments], fragments=fragments,
        reasons=list(dict.fromkeys(warnings)) or ["宽松字框确定同行；行内从左到右、换行从上到下；源字符均且仅归属一次"],
        source_glyph_ids=glyph_ids)
    return evidence
