from __future__ import annotations

import re

from invoice_issuer.extractor import extract_invoice_issuer
from order_date.candidate_extractor import extract_date_candidates
from order_date.models import OCRPage, SourceFile
from payment_info.extractor import bounds, compact, extract_invoice, extract_payment_time, relation
from payment_info.models import to_payload
from payment_info.transaction_time import label_match
from payment_info.item_verifier import order_items
from payment_info.pdf_text import read_pdf_text

from .models import Document


def _page_kind(page: OCRPage) -> str:
    from payment_info.order_paid import label_match as paid_label_match
    text = "".join(compact(b.normalized_text) for b in page.blocks)
    invoice = any(x in text for x in ("电子发票", "增值税发票", "发票号码", "价税合计"))
    matches = [label_match(b.normalized_text) for b in page.blocks]
    time_label = any(match and (match[0] in ("payment", "purchase") or match[1] == "订单创建时间") for match in matches)
    order = time_label or any(paid_label_match(b.normalized_text) and paid_label_match(b.normalized_text)[1] == "exact" for b in page.blocks) or any(x in text for x in ("订单详情", "订单编号", "订单号", "实付款", "实付金额"))
    # An invoice's optional order reference does not make it an order screenshot.
    strong_order = time_label or "订单详情" in text
    return "mixed" if invoice and strong_order else "invoice" if invoice else "order" if order else "unknown"


def labeled_values(pages, labels):
    """Find source text in a label block or its closest right/below value, with page evidence."""
    values = []
    for page in pages:
        for label in page.blocks:
            name = next((name for name in labels if name in compact(label.normalized_text)), None)
            if not name:
                continue
            text = compact(label.normalized_text)
            tail = text.split(name, 1)[1].lstrip(":：")
            if tail:
                values.append((tail, page.page_index, label.normalized_text, label.confidence))
                continue
            nearby = [(relation(label, bounds(b)), b) for b in page.blocks if b is not label]
            nearby = [(rel, b) for rel, b in nearby if rel is not None]
            if nearby:
                _, found = min(nearby, key=lambda pair: pair[0])
                values.append((found.normalized_text, page.page_index,
                               label.normalized_text + " → " + found.normalized_text,
                               min(label.confidence, found.confidence)))
    return values


def classify_and_extract(source: SourceFile, pages: tuple[OCRPage, ...], forced_kind: str | None = None, *, native_pages=None) -> dict:
    native = read_pdf_text(source.path) if native_pages is None else native_pages
    native_by_page = {p.page_index: p for p in native if p.blocks}
    all_page_ids = sorted({p.page_index for p in pages} | set(native_by_page))
    ocr_by_page = {p.page_index: p for p in pages}
    page_types = {str(index + 1): _page_kind(native_by_page.get(index, ocr_by_page.get(index))) for index in all_page_ids}
    for p in pages:
        if page_types[str(p.page_index + 1)] == "unknown":
            page_types[str(p.page_index + 1)] = _page_kind(p)
    kinds = set(page_types.values())
    kind = next(iter(kinds)) if len(kinds) == 1 else "mixed" if kinds else "unknown"
    order = extract_payment_time(source, pages)
    invoice = extract_invoice(source, pages, native_pages=native)
    if len(order.order_numbers) > 1 or any(len({c.value[:10] for c in order.time_candidates if c.time_type == kind}) > 1 for kind in ("payment", "purchase")):
        kind = "mixed"
    # Different invoice numbers on different PDF pages are distinct businesses.
    from payment_info.extractor import _invoice_header_fields
    primary_pages = tuple(native_by_page.get(index, ocr_by_page.get(index)) for index in all_page_ids)
    invoice_numbers = set(_invoice_header_fields(primary_pages)["numbers"])
    for value, _, _, _ in labeled_values(primary_pages, ("发票号码",)):
        invoice_numbers.update(re.findall(r"(?<!\d)(?:\d{20}|\d{8})(?!\d)", value))
    if len(invoice_numbers) > 1:
        kind = "mixed"
    kind = forced_kind or kind
    results = [order] if kind == "order" else [invoice] if kind == "invoice" else [order, invoice]
    data, evidence, statuses, warnings = {}, [], {}, []
    keys = ("reference_selection_reason", "time_ambiguous", "creation_time", "purchase_time", "order_regions", "payment_time", "time_precision", "time_candidates", "order_numbers", "transaction_reference_time",
            "transaction_time_type", "transaction_time_precision", "time_source_label", "time_match_method",
            "order_paid_amount", "order_paid_candidates")
    order_data = to_payload(order)
    data.update({k: order_data[k] for k in keys})
    data.update({k: to_payload(invoice)[k] for k in ("invoice_number", "invoice_amount", "items", "normalized_items", "item_rows", "item_verification", "field_sources", "field_comparisons")})
    if kind == "order":
        data.update(invoice_number=None, invoice_amount=None, items=[])
    elif kind == "invoice":
        for key in ("creation_time", "time_ambiguous", "reference_selection_reason", "purchase_time"):
            data.pop(key, None)
        data.pop("order_regions", None)
        data.update(order_paid_amount=None, order_paid_candidates=[])
        data.update(payment_time=None, time_precision=None, time_candidates=[], transaction_reference_time=None,
                    transaction_time_type=None, transaction_time_precision=None, time_source_label=None, time_match_method=None)
    for result in results:
        evidence.extend(result.evidence)
        statuses.update(result.field_status)
        warnings.extend(result.review_reasons)
    # Explicit order references can occur on either document type.
    order_refs = []
    for value, page, proof, confidence in labeled_values(pages, ("订单编号", "订单号")):
        found = re.match(r"[0-9A-Za-z-]{8,}", compact(value))
        if found:
            order_refs.append(found[0])
            evidence.append(f"第{page + 1}页订单号：{proof}")
    data["order_numbers"] = list(dict.fromkeys([*data["order_numbers"], *order_refs]))
    if kind != "invoice" and len(data["order_numbers"]) > 1:
        kind = "mixed"
        data.update(order_paid_amount=None, payment_time=None, purchase_time=None, transaction_reference_time=None,
                    transaction_time_type=None, transaction_time_precision=None, time_precision=None, creation_time=None,
                    reference_selection_reason="多个订单号，需逐单核对金额和时间")
        warnings.append("多个订单号，需逐单核对金额和时间")
    if kind == "order":
        rows, normalized, verification = order_items(pages)
        data.update(items=[row["text"] for row in rows], normalized_items=list(normalized), item_rows=list(rows), item_verification=verification)
        statuses["items"] = "NEEDS_REVIEW" if verification["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT") else "AUTO_ACCEPTED"
        if statuses["items"] == "NEEDS_REVIEW":
            warnings.append("商品名称核验：" + verification["label"])
            warnings.extend(verification.get("diagnostics", []))
        evidence.extend(f"第{row['page_index'] + 1}页订单商品：{row['text']}" for row in rows)
    for field, labels in (("merchant", ("商家名称", "店铺名称", "商户名称", "收款方")),
                          ("seller", ("销售方名称", "销售方信息名称"))):
        pdf_found = labeled_values(native, labels) if field == "seller" and kind == "invoice" else []
        if field == "seller" and kind == "invoice" and not pdf_found:
            native_issuer = extract_invoice_issuer("", source.relative_path, source.file_hash, native)
            if native_issuer.issuer_name:
                pdf_found = [(native_issuer.issuer_name, native_issuer.page_index or 0,
                              native_issuer.evidence_text, native_issuer.confidence_score)]
        ocr_found = labeled_values(pages, labels)
        found = pdf_found or ocr_found
        values = list(dict.fromkeys(v[0].strip() for v in found))
        data[field] = values[0] if len(values) == 1 else None
        statuses[field] = "AUTO_ACCEPTED" if len(values) == 1 and all(v[3] >= .85 for v in found) else "NEEDS_REVIEW"
        evidence.extend(f"第{p + 1}页{field}：{proof}" for _, p, proof, _ in found)
        if field == "seller" and kind == "invoice":
            data["field_sources"][field] = "pdf_text" if pdf_found else "ocr" if found else None
            data["field_comparisons"][field] = dict(pdf_text=[v[0] for v in pdf_found], ocr=[v[0] for v in ocr_found])
            if pdf_found and ocr_found and {v[0] for v in pdf_found} != {v[0] for v in ocr_found}:
                statuses[field] = "NEEDS_REVIEW"
                warnings.append("PDF文本层与OCR销售方不一致，以PDF为准并待复核")
            elif any(p.blocks for p in native) and not pdf_found and ocr_found:
                statuses[field] = "NEEDS_REVIEW"
                warnings.append("PDF文本层销售方缺失，采用OCR候选，需复核")
    if kind == "invoice" and not data["seller"]:
        issuer_pages = native if any(p.blocks for p in native) else pages
        issuer = extract_invoice_issuer("", source.relative_path, source.file_hash, issuer_pages)
        if issuer.issuer_name:
            data["seller"] = issuer.issuer_name
            statuses["seller"] = issuer.status
            evidence.append(f"销售方：{issuer.evidence_text}")
            data["field_sources"]["seller"] = "pdf_text" if issuer_pages is native else "ocr"
    dates = []
    pdf_dates = labeled_values(native, ("开票日期", "开票时间")) if kind == "invoice" else []
    ocr_dates = labeled_values(pages, ("开票日期", "开票时间"))
    for value, page, proof, confidence in pdf_dates or ocr_dates:
        # Reuse the calendar parser without inventing a payment time from an invoice date.
        from order_date.models import OCRTextBlock
        b = OCRTextBlock(value, value, confidence, ((0, 0), (100, 0), (100, 20), (0, 20)), page)
        dates.extend(c.normalized_datetime.date().isoformat() for c in extract_date_candidates((OCRPage(page, (b,)),)))
        evidence.append(f"第{page + 1}页开票日期：{proof}")
    dates = list(dict.fromkeys(dates))
    data["invoice_date"] = dates[0] if len(dates) == 1 and kind == "invoice" else None
    statuses["invoice_date"] = "AUTO_ACCEPTED" if len(dates) == 1 else "NEEDS_REVIEW"
    if kind == "invoice":
        data["field_sources"]["invoice_date"] = "pdf_text" if pdf_dates else "ocr" if ocr_dates else None
        data["field_comparisons"]["invoice_date"] = dict(pdf_text=[v[0] for v in pdf_dates], ocr=[v[0] for v in ocr_dates])
        if pdf_dates and ocr_dates and {compact(v[0]) for v in pdf_dates} != {compact(v[0]) for v in ocr_dates}:
            statuses["invoice_date"] = "NEEDS_REVIEW"
            warnings.append("PDF文本层与OCR开票日期不一致，以PDF为准并待复核")
        elif any(p.blocks for p in native) and not pdf_dates and ocr_dates:
            statuses["invoice_date"] = "NEEDS_REVIEW"
            warnings.append("PDF文本层开票日期缺失，采用OCR候选，需复核")
    if kind == "mixed":
        data.update(transaction_reference_time=None, transaction_time_type=None, transaction_time_precision=None,
                    time_source_label=None, time_match_method=None, reference_selection_reason="混合文档，请逐单核对日期")
    if kind in ("mixed", "unknown"):
        warnings.insert(0, "混合文档，请核对各页业务" if kind == "mixed" else "无法确定文档类型")
        statuses = {key: "NEEDS_REVIEW" for key in statuses}
    return dict(kind=kind, detected=data, field_status=statuses,
                evidence=list(dict.fromkeys(evidence)), warnings=list(dict.fromkeys(warnings)), page_types=page_types)
