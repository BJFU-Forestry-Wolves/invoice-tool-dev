from __future__ import annotations

import re
from decimal import Decimal

from order_date.candidate_extractor import extract_date_candidates
from order_date.models import OCRPage, OCRTextBlock, SourceFile

from .models import PaymentFileResult, TimeCandidate


PAYMENT_LABELS = ("支付时间", "付款时间", "支付日期", "付款日期", "支付成功时间", "付款成功时间")
OTHER_TIME_LABELS = ("下单时间", "创建时间", "订单时间", "成交时间", "发货时间", "收货时间", "开票时间", "完成时间", "退款时间")
MONEY_RE = re.compile(r"(?<![\d.])[-−]?\s*[¥￥]?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s*[.．]\s*([0-9]{2})(?!\d)")
ITEM_HEADERS = ("项目名称", "货物或应税劳务、服务名称", "货物或应税劳务服务名称", "货物或应税劳务", "服务名称")
OTHER_HEADERS = ("规格型号", "单位", "数量", "单价", "金额", "税率", "征收率", "税额")


def bounds(block: OCRTextBlock) -> tuple[float, float, float, float]:
    xs, ys = zip(*block.polygon)
    return min(xs), min(ys), max(xs), max(ys)


def compact(text: str) -> str:
    return "".join(text.split())


def relation(label: OCRTextBlock, box: tuple[float, float, float, float]) -> tuple[int, float] | None:
    x1, y1, x2, y2 = bounds(label)
    a, b, c, d = box
    h = max(1, y2 - y1)
    if abs((b + d - y1 - y2) / 2) <= min(h, max(1, d - b)) * .55 and a >= x1 and a - x2 <= h * 35:
        return 0, max(0, a - x2) / h
    if b >= y2 and b - y2 <= h * 1.8 and abs(a - x1) <= h * 4:
        return 1, (b - y2) / h
    return None


def _box(blocks) -> tuple[float, float, float, float]:
    boxes = [bounds(block) for block in blocks]
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def extract_payment_time(source: SourceFile, pages: tuple[OCRPage, ...]) -> PaymentFileResult:
    from dataclasses import replace
    from .transaction_time import extract_transactions
    from .order_paid import extract_order_paid
    result = extract_transactions(source, pages)
    paid = extract_order_paid(pages)
    from .order_regions import regions
    proposals = regions(pages, result.time_candidates, paid["order_paid_candidates"])
    if len(result.order_numbers) > 1:
        paid.update(order_paid_amount=None, status="NEEDS_REVIEW")
    from .item_verifier import order_items
    rows, normalized, verification = order_items(pages)
    reasons = tuple(dict.fromkeys([*result.review_reasons, *paid["review_reasons"]]))
    return replace(result, items=tuple(row["text"] for row in rows), item_rows=rows,
                   normalized_items=normalized, item_verification=verification,
                   order_paid_amount=paid["order_paid_amount"],
                   order_regions=tuple(proposals),
                   order_paid_candidates=tuple(paid["order_paid_candidates"]),
                   field_status={**result.field_status, "order_paid_amount": paid["status"],
                                 "order_items": "NEEDS_REVIEW" if verification["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT") else "AUTO_ACCEPTED"},
                   review_reasons=reasons, evidence=(*result.evidence, *paid["evidence"]),
                   status="NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED")


def _money(text: str) -> list[Decimal]:
    values = []
    for match in MONEY_RE.finditer(text):
        value = Decimal(match[1].replace(",", "") + "." + match[2])
        if "-" in match[0] or "−" in match[0]:
            value = -value
        values.append(value)
    return values


def _invoice_header_fields(pages):
    all_text = "".join(compact(b.normalized_text) for p in pages for b in p.blocks)
    supported = "电子发票" in all_text and any(x in all_text for x in ("增值税", "普通发票", "专用发票"))
    red = any(x in all_text for x in ("红字", "红冲", "负数发票"))
    amounts, numbers, items, evidence = [], [], [], []
    amount_low = number_low = False
    for page in pages:
        blocks = page.blocks
        for i, block in enumerate(blocks):
            text = compact(block.normalized_text)
            if "发票号码" in text:
                for b in blocks:
                    if b is block or (relation(block, bounds(b)) or (9,))[0] == 0:
                        found = re.findall(r"(?<!\d)(?:\d{20}|\d{8})(?!\d)", compact(b.normalized_text))
                        numbers.extend(found)
                        if found:
                            number_low |= min(b.confidence, block.confidence) < .85
            if not any(x in text for x in ("价税合计", "小写")):
                continue
            # With a separate total label, accept only amounts in the same row.
            matches = [(b, _money(b.normalized_text)) for b in blocks
                       if b is block or (relation(block, bounds(b)) or (9,))[0] == 0]
            for b, values in matches:
                if values:
                    amounts.extend(values)
                    amount_low |= min(block.confidence, b.confidence) < .85
                    evidence.append(f"第{page.page_index + 1}页金额：{block.normalized_text} → {b.normalized_text}")
    amounts = list(dict.fromkeys(amounts))
    numbers = list(dict.fromkeys(numbers))
    return dict(amounts=amounts, numbers=numbers, amount_low=amount_low, number_low=number_low,
                supported=supported, red=red, evidence=evidence)


def extract_invoice(source: SourceFile, pages: tuple[OCRPage, ...], native_pages=None) -> PaymentFileResult:
    from .pdf_text import read_pdf_text
    native = read_pdf_text(source.path) if native_pages is None else native_pages
    if pages:
        page_ids = {p.page_index for p in pages}
        native = tuple(p for p in native if p.page_index in page_ids)
    pdf = _invoice_header_fields(native)
    ocr = _invoice_header_fields(pages)
    has_native = any(p.blocks for p in native)
    amount_source = "pdf_text" if pdf["amounts"] else "ocr"
    number_source = "pdf_text" if pdf["numbers"] else "ocr"
    amount_data = pdf if amount_source == "pdf_text" else ocr
    number_data = pdf if number_source == "pdf_text" else ocr
    amounts, numbers = amount_data["amounts"], number_data["numbers"]
    amount_low, number_low = amount_data["amount_low"], number_data["number_low"]
    supported = pdf["supported"] if has_native else ocr["supported"]
    red = pdf["red"] or ocr["red"]
    evidence = ["PDF文本层优先，OCR仅辅助核验；文本层缺失字段的OCR值属于回退候选"] if has_native else []
    evidence += ["PDF文本层：" + text for text in pdf["evidence"]]
    evidence += ["OCR对照：" + text for text in ocr["evidence"]]
    amount = amounts[0] if len(amounts) == 1 else None
    from .item_verifier import invoice_items
    item_rows, normalized_items, item_verification = invoice_items(source, pages, amount, native_pages=native)
    items = [row["text"] for row in item_rows]
    evidence.extend(f"第{row['page_index'] + 1}页项目（{row['source']}）：{row['text']}" for row in item_rows)
    reasons, amount_reasons, item_reasons = [], [], []
    if has_native and amount_source == "ocr":
        amount_reasons.append("PDF文本层价税合计缺失，金额采用OCR回退候选，需复核")
    if has_native and number_source == "ocr":
        reasons.append("PDF文本层发票号码缺失，号码采用OCR回退候选，需复核")
    if pdf["amounts"] and ocr["amounts"] and set(pdf["amounts"]) != set(ocr["amounts"]):
        amount_reasons.append("PDF文本层与OCR价税合计不一致，以PDF为准并待复核")
    if pdf["numbers"] and ocr["numbers"] and set(pdf["numbers"]) != set(ocr["numbers"]):
        reasons.append("PDF文本层与OCR发票号码不一致，以PDF为准并待复核")
    if not supported:
        reasons.append("暂未适配的发票票种")
    if red or any(v < 0 for v in amounts):
        reasons.append("红字或负数发票需复核")
    if len(numbers) != 1:
        reasons.append("发票号码缺失或存在多个号码，需核对去重")
    if number_low:
        reasons.append("发票号码OCR置信度不足，需核对去重")
    if amount is None:
        amount_reasons.append("价税合计金额缺失或存在冲突")
    if amount_low:
        amount_reasons.append("金额OCR置信度不足")
    if not items or any("详见清单" in compact(x) or "详见销货清单" in compact(x) for x in items):
        item_reasons.append("商品/服务名称缺失或详见清单")
    if item_verification["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT"):
        item_reasons.append("商品名称核验：" + item_verification["label"])
        item_reasons.extend(item_verification["diagnostics"])
    return PaymentFileResult(source.bx_id, source.relative_path, source.file_hash, "invoice",
                             invoice_number=numbers[0] if len(numbers) == 1 else None,
                             invoice_amount=amount, items=tuple(items), normalized_items=normalized_items,
                             item_rows=item_rows, item_verification=item_verification,
                             field_sources={"invoice_amount": amount_source if amounts else None,
                                            "invoice_number": number_source if numbers else None,
                                            "items": item_verification["primary_source"]},
                             field_comparisons={"invoice_amount": {"pdf_text": [str(v) for v in pdf["amounts"]],
                                                                     "ocr": [str(v) for v in ocr["amounts"]]},
                                                "invoice_number": {"pdf_text": pdf["numbers"], "ocr": ocr["numbers"]}},
                             field_status={"invoice_amount": "NEEDS_REVIEW" if reasons or amount_reasons else "AUTO_ACCEPTED",
                                           "invoice_number": "NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED",
                                           "items": "NEEDS_REVIEW" if reasons or item_reasons else "AUTO_ACCEPTED"},
                             evidence=tuple(dict.fromkeys(evidence)),
                             review_reasons=tuple(reasons + amount_reasons + item_reasons),
                             status="NEEDS_REVIEW" if reasons or amount_reasons or item_reasons else "AUTO_ACCEPTED")
