from __future__ import annotations

from decimal import Decimal

from .models import PaymentFileResult, PaymentSummary


def aggregate_payments(bx_ids: list[str], results: tuple[PaymentFileResult, ...]) -> tuple[PaymentSummary, ...]:
    summaries = []
    for bx_id in dict.fromkeys(bx_ids):
        files = [r for r in results if r.bx_id.upper() == bx_id.upper()]
        # Dedupe within an expense and role, never across unrelated expense records.
        distinct = {(r.kind, r.file_hash): r for r in files}
        orders = [r for r in distinct.values() if r.kind == "order"]
        invoices = [r for r in distinct.values() if r.kind == "invoice"]
        reasons = list(dict.fromkeys(reason for r in distinct.values() for reason in r.review_reasons))
        if not orders:
            reasons.append("缺少订单截图")
        if not invoices:
            reasons.append("缺少发票")
        candidates = tuple(dict.fromkeys(c.value for r in orders for c in r.time_candidates if c.time_type == "payment"))
        times = {(r.payment_time, r.time_precision) for r in orders if r.payment_time}
        time_ok = bool(orders) and all(r.field_status.get("payment_time") == "AUTO_ACCEPTED" for r in orders)
        if len({v[:10] for v in candidates}) > 1 or len(times) > 1:
            reasons.append("多个支付时间冲突，需人工确认")
            time_ok = False
        order_numbers = {number for r in orders for number in r.order_numbers}
        if len(order_numbers) > 1:
            reasons.append("同一报销编号包含多个订单，未自动匹配订单与发票")
            time_ok = False
        payment_time, precision = next(iter(times)) if len(times) == 1 and len({v[:10] for v in candidates}) <= 1 else (None, None)
        references = {(r.transaction_reference_time, r.transaction_time_type) for r in orders if r.transaction_reference_time}
        reference_time, reference_type = next(iter(references)) if len(references) == 1 else (None, None)
        reference_ok = bool(orders) and len(references) == 1 and all(r.field_status.get("transaction_reference_time") == "AUTO_ACCEPTED" for r in orders)
        by_number = {}
        number_conflict = False
        for invoice in invoices:
            key = invoice.invoice_number or "hash:" + invoice.file_hash
            if key in by_number:
                prior = by_number[key]
                if prior.invoice_amount != invoice.invoice_amount or prior.items != invoice.items:
                    reasons.append(f"同一发票号码金额或内容冲突：{invoice.invoice_number}")
                    number_conflict = True
                # Keep the more conservative result for otherwise identical copies.
                elif invoice.status != "AUTO_ACCEPTED":
                    by_number[key] = invoice
            else:
                by_number[key] = invoice
        unique_invoices = list(by_number.values())
        amount_complete = bool(unique_invoices) and not number_conflict and all(r.invoice_amount is not None for r in unique_invoices)
        total = sum((r.invoice_amount for r in unique_invoices), Decimal("0")) if amount_complete else None
        # Repeated names from different invoices are retained; all per-invoice lines remain auditable.
        items = tuple(item for r in unique_invoices for item in r.items)
        amount_ok = amount_complete and all(r.field_status.get("invoice_amount") == "AUTO_ACCEPTED" for r in invoices)
        content_ok = bool(invoices) and not number_conflict and all(r.field_status.get("items") == "AUTO_ACCEPTED" for r in invoices)
        fields = {"payment_time": "AUTO_ACCEPTED" if time_ok else "NEEDS_REVIEW",
                  "payment_amount": "AUTO_ACCEPTED" if amount_ok else "NEEDS_REVIEW",
                  "items": "AUTO_ACCEPTED" if content_ok else "NEEDS_REVIEW"}
        fields["transaction_reference_time"] = "AUTO_ACCEPTED" if reference_ok else "NEEDS_REVIEW"
        required_fields = ("transaction_reference_time", "payment_amount", "items")
        summaries.append(PaymentSummary(bx_id, payment_time, precision, total, items, candidates,
                                        tuple(r.source_file for r in files), tuple(dict.fromkeys(reasons)), fields,
                                        "AUTO_ACCEPTED" if all(fields[k] == "AUTO_ACCEPTED" for k in required_fields) and not reasons else "NEEDS_REVIEW",
                                        transaction_reference_time=reference_time, transaction_time_type=reference_type,
                                        transaction_time_precision=next((r.transaction_time_precision for r in orders if r.transaction_reference_time == reference_time), None),
                                        normalized_items=tuple(name for r in unique_invoices for name in r.normalized_items),
                                        item_verification={r.source_file: r.item_verification for r in unique_invoices}))
    return tuple(summaries)
