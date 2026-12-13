"""Local invoice reader. Keep the v0.2.4 evidence pipeline and bypass raster OCR for usable PDFs."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from order_date.models import OCRPage, SourceFile
from order_date.ocr_normalizer import normalize_page
from payment_info.pdf_text import read_pdf_text
from standalone.business_export import _invoice_type
from standalone.extractor import classify_and_extract
from standalone.source_preview import SourceReference, SourceRenderer

renderer = SourceRenderer(32 * 1024 * 1024)
FORM_FIELDS = (
    "number",
    "date",
    "amount",
    "seller",
    "buyer",
    "purpose",
    "type",
    "uploader",
    "paid",
    "paid_date",
    "remarks",
    "tax",
    "net",
)
REQUIRED = {"number": "发票号码", "date": "开票日期", "amount": "价税合计", "seller": "销售方"}
MAX_PAGES = 50


def clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def money(value):
    raw = clean(value).replace("¥", "").replace(",", "").replace("−", "-")
    if not re.fullmatch(r"-?\d{1,12}(?:\.\d{1,2})?", raw):
        return ""
    return f"{Decimal(raw):.2f}"


def valid_day(raw):
    try:
        return date.fromisoformat(raw).isoformat() if raw else ""
    except (TypeError, ValueError):
        return ""


def validate(fields):
    values = {f: str(fields.get(f) or "").strip() for f in FORM_FIELDS}
    for f, v in values.items():
        if len(v) > (1600 if f == "remarks" else 240):
            raise ValueError("输入内容过长，请精简后保存")
        if "\x00" in v:
            raise ValueError("文本中含有无效字符")
    for f in ("date", "paid_date"):
        if values[f] and not valid_day(values[f]):
            raise ValueError("请核对日期，使用年-月-日格式")
    for f in ("amount", "paid", "tax", "net"):
        if values[f]:
            values[f] = money(values[f])
            if not values[f]:
                raise ValueError("金额应为数字，最多两位小数")
    values["number"] = clean(values["number"])
    if values["number"] and not re.fullmatch(r"[a-zA-Z0-9-]{4,40}", values["number"]):
        raise ValueError("请核对发票号码")
    return values


def problems(values):
    missing = [name for k, name in REQUIRED.items() if not values.get(k)]
    reasons = ["缺少" + "、".join(missing)] if missing else []
    if all(values.get(k) for k in ("tax", "net", "amount")) and Decimal(values["tax"]) + Decimal(
        values["net"]
    ) != Decimal(values["amount"]):
        reasons.append("不含税金额与税额之和不等于价税合计")
    return reasons


@lru_cache(maxsize=1)
def model():
    import cv2

    cv2.setNumThreads(1)
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(
        intra_op_num_threads=min(4, os.cpu_count() or 1),
        inter_op_num_threads=1,
        det_limit_side_len=1248,
        det_limit_type="max",
        max_side_len=2200,
        text_score=0.45,
    )


def rasterize(ref, index):
    image, count = renderer.render(ref, index, edge=1900)
    if count > MAX_PAGES:
        raise ValueError(f"超过 {MAX_PAGES} 页，请拆分文件后再识别")
    import numpy as np

    result, _ = model()(np.asarray(image)[:, :, ::-1].copy())
    result = result or []
    blocks = normalize_page(
        {
            "rec_texts": [x[1] for x in result],
            "rec_scores": [x[2] for x in result],
            "rec_polys": [x[0] for x in result],
        },
        index,
    )

    # A detector can merge the adjacent product and specification columns. Only
    # rerun the small product crop when the box crosses the header midpoint.
    def center(b):
        return sum(x for x, y in b.polygon) / len(b.polygon)

    item = next((b for b in blocks if clean(b.text) == "项目名称"), None)
    spec = next((b for b in blocks if clean(b.text) == "规格型号"), None)
    if item and spec and center(item) < center(spec):
        split = int((center(item) + center(spec)) / 2)
        line_height = max(y for x, y in item.polygon) - min(y for x, y in item.polygon)
        cutoff = max(y for x, y in item.polygon)
        updated = []
        for b in blocks:
            x1, y1 = map(min, zip(*b.polygon))
            x2, y2 = map(max, zip(*b.polygon))
            if (
                "*" in b.text
                and x1 < center(item)
                and x2 > split + line_height
                and y1 >= cutoff - line_height * 0.5
                and len(updated) < 90
            ):
                # Project the end of the centered item label onto the page grid.
                right = int(min(x2, split + line_height * 1.05))
                crop = image.crop((max(0, int(x1) - 5), max(0, int(y1) - 1), right, int(y2) + 2))
                rec, _ = model()(
                    np.asarray(crop)[:, :, ::-1].copy(), use_det=False, use_cls=False, use_rec=True
                )
                if rec and len(rec[0]) == 2:
                    text, confidence = rec[0]
                    part = clean(text)
                    before = clean(b.text)
                    if (
                        confidence > 0.8
                        and before.startswith(part)
                        and part.count("*") >= 2
                        and part.rsplit("*", 1)[1]
                        and len(before) > len(part)
                    ):
                        b = replace(
                            b, text=text, normalized_text=text, confidence=min(confidence, b.confidence)
                        )
            updated.append(b)
        blocks = tuple(updated)
    # Seals often split the title. Re-read the header band on landscape invoices.
    if image.width > image.height and any("发票" in b.text for b in blocks):
        w, h = image.size
        rect = (int(0.30 * w), int(0.047 * h), int(0.68 * w), int(0.119 * h))
        band = np.asarray(image.crop(rect))[:, :, ::-1].copy()
        title, _ = model()(band, use_det=False, use_cls=False, use_rec=True)
        if (
            title
            and title[0][1] > 0.82
            and re.fullmatch(r"电子发票[(]?(?:增值税)?(?:普通|专用)发票[)]?", clean(title[0][0]))
        ):
            x, y, u, v = rect
            extra = normalize_page(
                {
                    "rec_texts": [title[0][0]],
                    "rec_scores": [title[0][1]],
                    "rec_polys": [[[x, y], [u, y], [u, v], [x, v]]],
                },
                index,
            )
            blocks = extra + blocks
    return OCRPage(index, blocks, image.size, "image_top_left"), count


def value_from_words(words, pattern):
    for i, w in enumerate(words):
        m = re.search(pattern, w)
        if not m:
            continue
        v = w[m.end() :].strip(" :：")
        if not v and i + 1 < len(words):
            v = words[i + 1].strip(" :：")
        if v:
            return v
    return ""


def party(raw):
    text = re.sub(r"^(?:购[买方信息]*|销[售方信息]*|购货方|销货方)?名?称?[:：]+", "", clean(raw))
    return re.split(
        r"(?:(?:统一社会)?信用代码|纳税人识别号|统一社会信用代码|开户行|地址、电话|销售方信息)", text
    )[0].strip(":")


def details(pages, payload):
    d = payload["detected"]
    blocks = [b for p in pages for b in p.blocks]
    words = [clean(b.normalized_text) for b in blocks]
    text = "\n".join(words)
    header = "".join(words[:16])
    values = dict.fromkeys(FORM_FIELDS, "")
    names = []
    for i, b in enumerate(blocks):
        w = words[i]
        if re.search("名称[:：]", w) and not re.search("项目名称|货物名称|商品名称", w):
            v = party(w.split("名称:", 1)[-1])
            if not v and i + 1 < len(words):
                v = party(words[i + 1])
            if v and len(v) >= 2:
                names.append((min(x for x, y in b.polygon), v, w))
    names = sorted(names, key=lambda item: item[0])
    seller = party(d.get("seller"))
    if names:
        if len(names) > 1 or names[0][2].startswith("购"):
            values["buyer"] = names[0][1]
        if len(names) > 1 or names[-1][2].startswith("销"):
            seller = names[-1][1]
    if not seller:
        seller = party(value_from_words(words, r"(?:销售方|销方)(?:信息)?名称"))
    if seller and not re.search(r"发票号|^\d+$|开票日期|购买方|^项目", seller):
        values["seller"] = seller
    rawno = clean(d.get("invoice_number"))
    if not rawno:
        rawno = value_from_words(words, r"发票号码|发票号(?=:)")
    m = re.search(r"(?<!\d)(?:\d{20}|\d{8})(?!\d)", rawno)
    if m:
        values["number"] = m[0]
    values["date"] = valid_day(d.get("invoice_date"))
    if not values["date"]:
        m = re.search(r"开票(?:日期|时间):?\s*(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})", text)
        if m:
            values["date"] = valid_day("%04d-%02d-%02d" % tuple(map(int, m.groups())))
    values["amount"] = money(d.get("invoice_amount"))
    if not values["amount"]:
        m = re.search(r"小写\)?[:]?\s*¥?\s*(-?[\d,]+[.]\d{2})", text)
        if m:
            values["amount"] = money(m[1])
    typ = _invoice_type(pages)["value"]
    if not typ and "发票" in header:
        typ = (
            "增值税电子专用发票"
            if "专用发票" in header
            else (
                "增值税电子普通发票"
                if "普通发票" in header and "电子" in header
                else "普通发票"
                if "普通发票" in header
                else "电子发票"
                if "电子发票" in header
                else ""
            )
        )
    if typ in ("普通发票", "专用发票") and len(values["number"]) == 20 and "电子" in text:
        typ = "增值税电子" + typ
    values["type"] = typ or ""
    items = d.get("normalized_items") or d.get("items") or []
    values["purpose"] = "、".join(
        dict.fromkeys(clean(x) for x in items if x and clean(x) not in ("合", "计", "合计", "价税合计"))
    )[:200]
    if not values["purpose"]:
        m = re.search(r"[*][^*\n]+[*]([^\n]+)", text)
        if m:
            values["purpose"] = m[1][:100]
    amounts = [money(x) for x in re.findall(r"¥\s*(-?[\d,]+\.\d{2})", text)]
    if (
        len(amounts) >= 3
        and all(amounts[-3:])
        and amounts[-1] == values["amount"]
        and Decimal(amounts[-3]) + Decimal(amounts[-2]) == Decimal(amounts[-1])
    ):
        values["net"], values["tax"] = amounts[-3:-1]
    for w in words:
        if w.startswith("备注:") or (
            "购买" in w and ("费用" in w or "服务费" in w) and "名称:" not in w
        ):
            values["remarks"] = w.removeprefix("备注:")[:600]
            break
    return values, text


def field_evidence(pages, values):
    """Keep only local, attributable evidence. Never guess an ambiguous rectangle."""
    items = {}
    currency = []

    def add(key, value, page, block):
        if not value or len(items.get(key, [])) >= 16:
            return
        source = "pdf" if page.coordinate_space == "pdf_top_left" else "ocr"
        polygon = block.polygon
        box = None
        if polygon:
            xs, ys = zip(*polygon)
            box = (min(xs), min(ys), max(xs), max(ys))
        item = dict(value=value, source=source, page=page.page_index,
                    evidence=block.text[:200], score=float(block.confidence),
                    bbox=box, size=page.page_size, rotation=page.rotation if source == "pdf" else 0,
                    space=page.coordinate_space if source == "pdf" else "display_top_left")
        if item not in items.setdefault(key, []):
            items[key].append(item)

    for page in pages:
        previous = ""
        for block in page.blocks:
            word = clean(block.normalized_text)
            context = previous[-10:] + word
            for m in re.finditer(r"(?<!\d)(\d{20}|\d{8})(?!\d)", word):
                if m[1] == values["number"] or "发票号" in context:
                    add("number", m[1], page, block)
            for m in re.finditer(r"(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})", word):
                day = valid_day("%04d-%02d-%02d" % tuple(map(int, m.groups())))
                if day == values["date"] or "开票" in context:
                    add("date", day, page, block)
            for m in re.finditer(r"(?<![\d.])-?[\d,]+\.\d{2}(?!\d)", word):
                value = money(m[0])
                if "¥" in word[:m.start()] or previous.endswith("¥"):
                    currency.append((value, page, block))
                if re.search("小写|价税合计", context) or value == values["amount"]:
                    add("amount", value, page, block)
            for key in ("seller", "buyer", "type", "purpose", "remarks"):
                v = clean(values[key])
                if v and v in word:
                    add(key, values[key], page, block)
            product = re.search(r"\*[^*]+\*([^*]+)", word)
            if product and values["purpose"]:
                add("purpose", product[1][:200], page, block)
            previous = word
    if len(currency) >= 3:
        for k, (amount, page, block) in zip(("net", "tax", "amount"), currency[-3:]):
            if values[k] == amount:
                add(k, amount, page, block)
    return items


def read_invoice(path, digest, progress=lambda *_: None, force_ocr=False):
    path = Path(path)
    st = path.stat()
    src = SourceFile("", path, path.name, digest, path.suffix.lower(), st.st_size, st.st_mtime_ns)
    ref = SourceReference(digest, digest, str(path))
    native = ()
    raster = []
    method = "PDF 文本"
    if src.extension == ".pdf":
        import pypdfium2 as pdfium

        with pdfium.PdfDocument(path) as pdf:
            if len(pdf) > MAX_PAGES:
                raise ValueError(f"超过 {MAX_PAGES} 页，请拆分文件后再识别")
        if not force_ocr:
            native = read_pdf_text(path)
    else:
        from PIL import Image

        with Image.open(path) as image:
            if image.width * image.height > 60_000_000:
                raise ValueError("图片超过 6000 万像素，请先缩小")
    if native:
        native = tuple(
            p
            for p in native
            if len("".join(b.normalized_text for b in p.blocks)) > 30
            and any("发票" in b.normalized_text or "价税合计" in b.normalized_text for b in p.blocks)
        )
    n = len(native)
    if src.extension == ".pdf":
        with pdfium.PdfDocument(path) as pdf:
            n = len(pdf)
    else:
        n = 1
    idx = 0
    known = {p.page_index for p in native}
    while idx < n:
        if idx not in known:
            method = "内置 OCR" if not native else "PDF + OCR"
            progress("正在识别图片", idx + 1, n)
            page, n = rasterize(ref, idx)
            raster.append(page)
        idx += 1
    all_pages = sorted([*native, *raster], key=lambda p: p.page_index)
    if not any(p.blocks for p in all_pages):
        raise ValueError("没有读到文字，请尝试更清晰的图片")
    payload = classify_and_extract(src, tuple(raster), native_pages=native)
    values, text = details(all_pages, payload)
    issues = problems(values)
    if payload["kind"] == "mixed" or len(set(re.findall(r"发票号码:?\s*(\d{20}|\d{8})", text))) > 1:
        issues.insert(0, "文件可能含多张发票，请拆分或仔细核对")
    if payload["kind"] not in ("invoice", "mixed"):
        issues.append("未确认发票类型，请核对原件")
    if raster:
        issues.append("图片文字由 OCR 提取，请核对金额和票号")
    if not values["purpose"]:
        issues.append("请补充用途")
    candidates = field_evidence(all_pages, values)
    for k, label in (("number", "发票号码"), ("date", "开票日期"), ("amount", "价税合计")):
        if len({c["value"] for c in candidates.get(k, [])} | ({values[k]} if values[k] else set())) > 1:
            issues.append(label + "存在多个候选，请核对")
    return dict(fields=values, candidates=candidates, raw=text[:60000], issues=issues, method=method, pages=n)
