"""Read-only source rendering and explicit, conservative evidence positioning."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
import threading

from order_date.hashing import sha256_path
from order_date.pdf_lock import PDF_LOCK


class SourceChangedError(ValueError):
    pass


@dataclass(frozen=True)
class SourceReference:
    file_id: str
    file_hash: str
    path: str


@dataclass(frozen=True)
class ProblemAnchor:
    field: str
    message: str
    page_index: int = 0
    bbox: tuple | None = None
    coordinate_space: str | None = None
    page_size: tuple | None = None
    rotation: int | None = None
    comparison: str = ""
    priority: int = 2
    original: str = ""
    normalized: str = ""
    other: str = ""
    source_name: str = ""
    sources: tuple[dict, ...] = ()
    basis: tuple[str, ...] = ()
    status: str = ""
    layout_repair: dict | None = None
    issue_code: str = ""
    severity: str = "INFO"
    action: str = ""


def anchors(document, issues=()):
    result = []
    covered_issues = set()
    rows = document.values.get("item_rows", [])
    for index, row in enumerate(rows, 1):
        status = row.get("verification_status", "")
        repair = row.get("layout_repair")
        sources = [row, *row.get("comparisons", [])]
        if row.get("native_original"):
            sources.append(row["native_original"])
        unique, seen = [], set()
        for source in sources:
            identity = (source.get("source", "ocr"), source.get("text"), source.get("spec"),
                        source.get("page_index", 0), str(source.get("bbox")))
            if identity not in seen:
                seen.add(identity)
                unique.append({**source, "source": source.get("source") or "ocr"})
        basis = tuple(dict.fromkeys([*row.get("verification_warnings", []), *row.get("verification_evidence", [])]))
        manual = {name: document.overrides[name] for name in ("items", "normalized_items") if name in document.overrides}
        if manual:
            basis += ("本文件有人工商品修正，仍保留；本面板按原始商品行展示证据，不自动将整份人工列表按行对应。",)
        result.append(ProblemAnchor("items", f"商品 {index} · 第{row.get('page_index', 0)+1}页｜" + row.get("text", "商品行")[:45], row.get("page_index", 0),
            tuple(row["bbox"]) if row.get("bbox") else None, row.get("coordinate_space"),
            tuple(row["page_size"]) if row.get("page_size") else None, row.get("rotation"),
            "票面原文：" + row.get("text", "") + "\n规范名称：" + row.get("normalized_name", "") +
            "\n核验：" + row.get("verification_label", status) + "\n" + "\n".join(row.get("verification_warnings", [])) +
            "\n" + "\n".join(c.get("source", "") + "对照：" + c.get("text", "") for c in row.get("comparisons", [])),
            0 if status == "SOURCE_CONFLICT" else 1 if status == "SUSPICIOUS" or repair and repair.get("status") == "NEEDS_REVIEW" else 2 if repair and repair.get("status") == "AUTO_REPAIRED" else 3,
            row.get("text", ""), row.get("normalized_name", ""),
            "；".join(c.get("source", "") + "：" + c.get("text", "") for c in row.get("comparisons", [])),
            row.get("source", "ocr"), tuple(unique), basis, row.get("verification_label") or
            {"SOURCE_CONFLICT":"来源冲突", "SUSPICIOUS":"存在疑点", "MULTI_SOURCE_CONSISTENT":"多来源一致",
             "SINGLE_SOURCE_AVAILABLE":"单来源可用"}.get(status, "待核对"), repair))
        if row.get("extraction_method") == "order_card" and row.get("spec_bbox"):
            spec = row.get("spec_original") or row.get("spec") or ""
            result.append(ProblemAnchor("items", f"商品 {index} 选购规格 · 第{row.get('page_index', 0)+1}页：{spec[:35]}",
                row.get("page_index", 0), tuple(row["spec_bbox"]), row.get("coordinate_space"),
                tuple(row["page_size"]) if row.get("page_size") else None, row.get("rotation"),
                comparison="订单选购规格原文：" + spec, priority=3, original=spec,
                source_name="ocr", sources=({**row, "text": spec, "bbox": row["spec_bbox"]},),
                basis=("选购规格单独保留，不将商品标题列举的全部参数作为所选规格",), status=row.get("verification_label", "单来源可用")))
    for field, label in (("invoice_amount", "价税合计"), ("invoice_number", "发票号码"),
                         ("seller", "销售方"), ("invoice_date", "开票日期")):
        comparison = document.values.get("field_comparisons", {}).get(field, {})
        pdf, ocr = comparison.get("pdf_text", []), comparison.get("ocr", [])
        if pdf and ocr and pdf != ocr:
            field_issues = [issue for issue in issues if issue.startswith("PDF文本层与OCR" + label)]
            covered_issues.update(field_issues)
            sources = tuple(dict(source=name, text="；".join(values), page_index=0)
                            for name, values in (("pdf_text", pdf), ("ocr", ocr)))
            result.append(ProblemAnchor(field, label, priority=0, original=str(document.values.get(field) or ""),
                sources=sources, basis=tuple(field_issues) + ("PDF与OCR内容不一致；采用值保留当前识别或人工修正结果，请核对原件。",), status="来源差异"))
    for candidate in document.values.get("order_paid_candidates", []):
        reasons = candidate.get("review_reasons", [])
        accepted = document.field_status.get("order_paid_amount") == "AUTO_ACCEPTED"
        result.append(ProblemAnchor("order_paid_amount", "订单实付款 · " + candidate.get("label", "") + " · " + candidate.get("value", ""),
            candidate.get("page_index", 0), tuple(candidate["bbox"]) if candidate.get("bbox") else None,
            candidate.get("coordinate_space"), tuple(candidate["page_size"]) if candidate.get("page_size") else None,
            candidate.get("rotation"), candidate.get("evidence", ""), 3 if accepted else 1,
            original=str(document.values.get("order_paid_amount") or ""),
            sources=tuple({**c, "source": "ocr", "text": c.get("evidence", "")} for c in candidate.get("occurrences", [candidate])),
            basis=tuple(reasons) + (candidate.get("evidence", ""), "匹配方式：" + candidate.get("match_method", "")) +
                (("已人工修正，当前采用值：" + str(document.overrides["order_paid_amount"]),) if "order_paid_amount" in document.overrides else ()),
            status="已人工修正" if "order_paid_amount" in document.overrides else
                "自动采用" if accepted and candidate.get("match_method") == "exact" and not reasons else "参考候选" if accepted else "金额候选，待核对"))
    for candidate in document.values.get("time_candidates", []):
        result.append(ProblemAnchor("transaction_reference_time", candidate.get("evidence", "时间候选"),
            candidate.get("page_index", 0), tuple(candidate["bbox"]) if candidate.get("bbox") else None,
            candidate.get("coordinate_space"), tuple(candidate["page_size"]) if candidate.get("page_size") else None,
            candidate.get("rotation"), candidate.get("evidence", ""),
            1 if candidate.get("match_method") == "fuzzy" else 3,
            original=candidate.get("value", ""), sources=({**candidate, "source": "ocr", "text": candidate.get("value", "")},),
            basis=(candidate.get("evidence", ""),), status="模糊匹配待复核" if candidate.get("match_method") == "fuzzy" else "时间候选"))
    remaining = [issue for issue in issues if issue not in covered_issues and not (rows and issue.startswith("商品名称核验："))]
    if remaining:
        for issue in dict.fromkeys(remaining):
            result.append(ProblemAnchor("", issue, priority=0 if "冲突" in issue else 1,
                basis=(issue,), status="待核对"))
    # Keep the selector focused on doubts whenever any exist. Clean documents
    # still expose their product rows for normal source inspection.
    result = [point for point in result if point.priority < 3] or result
    from payment_info.review_issues import describe_reason
    detailed = []
    for point in result:
        reasons = list(point.basis)
        if point.field == "items":
            if point.status in ("来源冲突", "来源差异"):
                reasons.insert(0, "商品名称冲突")
            elif point.status == "存在疑点" and not reasons:
                reasons.append("商品名称缺少充分核验依据")
            if point.layout_repair and point.layout_repair.get("status") == "NEEDS_REVIEW":
                reasons.insert(0, "商品行排序归属不明确")
        if point.field == "order_paid_amount" and len({c.get("value") for c in document.values.get("order_paid_candidates", []) if c.get("match_method") != "uncertain"}) > 1:
            reasons.insert(0, "实付款存在不同金额候选：" + "、".join(dict.fromkeys(c.get("value", "") for c in document.values.get("order_paid_candidates", []))))
        if point.field in ("invoice_amount", "invoice_number", "seller", "invoice_date") and point.priority == 0:
            label = {"invoice_amount":"价税合计", "invoice_number":"发票号码", "seller":"销售方", "invoice_date":"开票日期"}[point.field]
            reasons.insert(0, "PDF文本层与OCR" + label + "不一致")
        if point.layout_repair and point.layout_repair.get("status") == "NEEDS_REVIEW":
            point = replace(point, priority=1)
        if point.priority >= 2:
            detailed.append(replace(point, action="对照原件查看识别结果。"))
            continue
        issue = describe_reason(reasons[0] if reasons else point.message, point.field,
            corrected=point.field in document.overrides or point.field == "items" and "normalized_items" in document.overrides,
            confirmed=document.reviewed and document.active and not document.excluded)
        detailed.append(replace(point, field=issue.field, status=issue.description, issue_code=issue.code,
                                severity=issue.severity, action=issue.action,
                                priority=0 if issue.severity == "ERROR" else point.priority))
    detailed.sort(key=lambda a: (a.priority, a.bbox is None))
    return detailed or [ProblemAnchor("", "；".join(issues) or "整页核对", status="无识别异常", action="对照原件查看识别结果。")]


def project_box(anchor, width, height):
    """Coordinates must describe the displayed page, including known rotation."""
    if not anchor.bbox or not anchor.page_size or anchor.rotation is None:
        return None
    if anchor.coordinate_space not in ("display_top_left", "pdf_top_left", "ocr_top_left"):
        return None
    w, h = anchor.page_size
    if w <= 0 or h <= 0:
        return None
    x1, y1, x2, y2 = anchor.bbox
    if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
        return None
    if anchor.coordinate_space in ("pdf_top_left", "ocr_top_left"):
        rotation = anchor.rotation % 360
        if rotation == 90:
            x1, y1, x2, y2 = h-y2, x1, h-y1, x2
            w, h = h, w
        elif rotation == 180:
            x1, y1, x2, y2 = w-x2, h-y2, w-x1, h-y1
        elif rotation == 270:
            x1, y1, x2, y2 = y1, w-x2, y2, w-x1
            w, h = h, w
        elif rotation != 0:
            return None
    # An unexpected crop or orientation must fall back to an unmarked whole page.
    if abs((w/h) / (width/height) - 1) > .02:
        return None
    return x1 / w * width, y1 / h * height, x2 / w * width, y2 / h * height


class SourceRenderer:
    def __init__(self, capacity_bytes=48 * 1024 * 1024):
        self.capacity = capacity_bytes
        self.cache = OrderedDict()
        self.bytes = 0
        self.lock = threading.Lock()

    def render(self, reference, page_index=0, edge=1400):
        from PIL import Image, ImageOps
        path = Path(reference.path)
        if sha256_path(path) != reference.file_hash:
            raise SourceChangedError("原件内容已变化，请重新扫描；旧确认不可用于新内容")
        key = (reference.file_hash, page_index, edge)
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        if path.suffix.lower() == ".pdf":
            import pypdfium2 as pdfium
            with PDF_LOCK, pdfium.PdfDocument(path) as pdf:
                count = len(pdf)
                if not 0 <= page_index < count:
                    raise ValueError("页码超出范围")
                page = pdf[page_index]
                try:
                    scale = min(4, edge / max(page.get_size()))
                    bitmap = page.render(scale=scale)
                    try:
                        image = bitmap.to_pil().convert("RGB").copy()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
        else:
            with Image.open(path) as original:
                count = getattr(original, "n_frames", 1)
                original.seek(page_index)
                image = ImageOps.exif_transpose(original).convert("RGB")
                image.thumbnail((edge, edge))
        size = image.width * image.height * 3
        value = (image, count)
        with self.lock:
            if key not in self.cache and size <= self.capacity:
                while self.cache and self.bytes + size > self.capacity:
                    _, old = self.cache.popitem(last=False)
                    self.bytes -= old[0].width * old[0].height * 3
                self.cache[key] = value
                self.bytes += size
        return value
