"""Explicit, mutually unique association. Never confirms OCR fields."""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .models import BusinessGroup
from .review import conflict_ids, group_summary, normalize_name, trusted_amount, verify_sources

AUTO_LINK_VERSION = "auto-link-1"
AMOUNT_DATE_VERSION = "amount-date-1"
MODES = {"amount-date": "金额＋日期", "strict": "严格匹配"}


def association_version_valid(group):
    return group.association_version in (AUTO_LINK_VERSION, AMOUNT_DATE_VERSION)


def association_mode(workspace, mode=None):
    value = mode or workspace.association_settings.get("mode", "amount-date")
    if value not in MODES:
        raise ValueError("未知关联模式")
    return value


def _amount(document):
    field = "order_paid_amount" if document.effective_kind == "order" else "invoice_amount"
    try:
        value = Decimal(str(document.values.get(field)))
        return value if value.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _numbers(document):
    return {str(n) for n in document.values.get("order_numbers", []) if re.fullmatch(r"[A-Za-z0-9-]{8,}", str(n))}


def _models(document):
    return {normalize_name(row["spec"]) for row in document.values.get("item_rows", []) if row.get("spec")}


def _model_conflict(order, invoice):
    a, b = _models(order), _models(invoice)
    return bool(a and b and not b.issubset(a))


def _item_agreement(order, invoice):
    def terms(d):
        values = d.values.get("normalized_items", d.values.get("items", []))
        return {normalize_name(re.sub(r"^\*[^*]+\*", "", s)) for s in values if "详见清单" not in s}
    a, b = terms(order), terms(invoice)
    return bool(a and a == b and all(len(t) >= 4 for t in a)) and not _model_conflict(order, invoice)


def auto_link(workspace, progress_callback=None, *, mode=None):
    from task_progress import emit_progress
    mode = association_mode(workspace, mode)
    verify_sources(workspace,progress_callback=progress_callback)
    # A rule update invalidates only automatic associations, preserving all
    # manual field decisions and the old association evidence.
    for group in workspace.groups:
        if group.confirmation_method == "automatic" and group.confirmed and not association_version_valid(group):
            group.confirmed = False
            group.warnings.append("自动关联规则变化，需要重新判定")
    occupied = {fid for g in workspace.groups if g.confirmed for fid in g.file_ids}
    used_numbers = {workspace.document(fid).values.get("invoice_number") for fid in occupied} - {None, ""}
    conflicts = conflict_ids(workspace)
    documents = [d for d in workspace.documents if d.active and not d.excluded and d.file_id not in occupied and d.file_id not in conflicts]
    orders = [d for d in documents if d.effective_kind == "order"]
    invoices = [d for d in documents if d.effective_kind == "invoice" and d.values.get("invoice_number") not in used_numbers]
    # Same-number identical invoices represent one invoice, irrespective of bytes.
    unique = {}
    for invoice in sorted(invoices, key=lambda d: d.file_id):
        unique.setdefault(invoice.values.get("invoice_number") or invoice.file_id, invoice)
    invoices = list(unique.values())
    rejected = {tuple(pair) for pair in workspace.rejected}
    by_id = {d.file_id: d for d in workspace.documents}
    rejected_numbers = {(order_id, by_id[invoice_id].values.get("invoice_number"))
                        for order_id, invoice_id in rejected if invoice_id in by_id and by_id[invoice_id].values.get("invoice_number")}
    def refused(order, invoice):
        return (order.file_id, invoice.file_id) in rejected or (order.file_id, invoice.values.get("invoice_number")) in rejected_numbers
    candidates = []
    diagnostics = {}
    def explain(document, reason):
        diagnostics.setdefault(document.file_id, []).append(reason)
    emit_progress("associate",0,len(orders),callback=progress_callback)
    for index,order in enumerate(orders,1):
        emit_progress("associate",index-1,len(orders),order.paths[0],callback=progress_callback)
        if mode == "amount-date":
            value = _amount(order)
            if value is None:
                explain(order, "订单实付款缺失或无效，无法关联")
                continue
            same_orders = [d for d in orders if _amount(d) == value]
            same_invoices = [d for d in invoices if _amount(d) == value]
            # Count the full amount bucket before date/trust/rejection filters.
            if len(same_orders) > 1 or len(same_invoices) > 1:
                for document in [*same_orders, *same_invoices]:
                    explain(document, "同金额存在多个候选，需要单独确认")
                continue
            if not same_invoices:
                explain(order, "没有价税合计与订单实付款一致的待关联发票")
                continue
            invoice = same_invoices[0]
            reason = None
            if refused(order, invoice):
                reason = "存在人工拒绝的匹配，已保留人工决定"
            elif not trusted_amount(order, "order_paid_amount") or not trusted_amount(invoice, "invoice_amount"):
                reason = "金额缺失或尚未核实，无法自动关联"
            reference = order.values.get("transaction_reference_time", order.values.get("payment_time"))
            if (not reason and order.field_status.get("transaction_reference_time") == "NEEDS_REVIEW"
                    and "transaction_reference_time" not in order.overrides and "payment_time" not in order.overrides
                    and not order.reviewed):
                reason = "报销参考日期尚未核实"
            od, invd = _day(reference), _day(invoice.values.get("invoice_date"))
            if not reason and (od is None or invd is None):
                reason = "交易参考日期或开票日期缺失／无效，需要人工确认"
            if not reason and invd < od:
                reason = "开票日期早于交易参考日期，需要人工确认"
            if reason:
                explain(order, reason)
                explain(invoice, reason)
            else:
                candidates.append((order, [invoice], ["已核实金额一致", "同金额订单和发票均唯一", f"开票日期 {invd} 不早于交易参考日期 {od}"]))
            continue
        direct = [i for i in invoices if _numbers(order) & _numbers(i)]
        if direct:
            # Reject competing orders even if their pair was previously rejected.
            competing = any(other.file_id != order.file_id and _numbers(other) & _numbers(i) for i in direct for other in orders)
            if competing or any(refused(order, i) for i in direct):
                for document in [order, *direct]:
                    explain(document, "共同订单号存在竞争订单或已拒绝匹配")
                continue
            if not trusted_amount(order, "order_paid_amount") or any(not trusted_amount(i, "invoice_amount") or _model_conflict(order, i) for i in direct):
                for document in [order, *direct]:
                    explain(document, "共同订单号匹配，但金额缺失、尚未核实或商品型号冲突")
                continue
            total = sum((Decimal(i.values["invoice_amount"]) for i in direct), Decimal("0"))
            if total == Decimal(order.values["order_paid_amount"]):
                candidates.append((order, direct, ["共同订单号明确，且不存在竞争订单", "订单实付款与发票含税金额合计一致"]))
            else:
                for document in [order, *direct]:
                    explain(document, "共同订单号匹配，但发票含税合计与订单实付款不一致")
            continue
        for invoice in invoices:
            if refused(order, invoice):
                continue
            # Different explicit numbers must never be overridden by an amount.
            if _numbers(order) and _numbers(invoice) and _numbers(order).isdisjoint(_numbers(invoice)):
                continue
            if not trusted_amount(order, "order_paid_amount") or not trusted_amount(invoice, "invoice_amount") or _model_conflict(order, invoice):
                continue
            if Decimal(order.values["order_paid_amount"]) != Decimal(invoice.values["invoice_amount"]):
                continue
            merchant, seller = normalize_name(order.values.get("merchant")), normalize_name(invoice.values.get("seller"))
            names = bool(merchant and merchant == seller)
            items = _item_agreement(order, invoice) and all(d.reviewed or "items" in d.overrides or d.field_status.get("items") == "AUTO_ACCEPTED" for d in (order, invoice))
            if names or items:
                candidates.append((order, [invoice], ["已核实金额一致", "商家与销售方名称完全一致" if names else "商品主体及规格一致"]))
    # Check the entire graph, never the top-three UI suggestion list.
    counts = {}
    for order, matched, _ in candidates:
        for fid in [order.file_id, *(d.file_id for d in matched)]:
            counts[fid] = counts.get(fid, 0) + 1
    created = []
    for order, matched, evidence in candidates:
        ids = [order.file_id, *(d.file_id for d in matched)]
        if any(counts[fid] != 1 for fid in ids):
            for document in [order, *matched]:
                explain(document, "存在多个竞争候选，无法唯一确定关联")
            continue
        notes = []
        if mode == "amount-date":
            for invoice in matched:
                if _numbers(order) and _numbers(invoice) and _numbers(order).isdisjoint(_numbers(invoice)):
                    notes.append("订单与发票订单号不同；按金额＋日期确定关联，原差异保留")
                if _model_conflict(order, invoice):
                    notes.append("订单与发票商品规格不同，商品字段仍需核对")
                if order.values.get("items") and invoice.values.get("items") and not _item_agreement(order, invoice):
                    notes.append("订单与发票商品文字不同，商品字段仍需核对")
                merchant, seller = normalize_name(order.values.get("merchant")), normalize_name(invoice.values.get("seller"))
                if merchant and seller and merchant != seller:
                    notes.append("商家与销售方名称不同；本模式未以名称作为关联门槛")
        group = BusinessGroup("G-" + uuid.uuid4().hex[:12], ids,
            {fid: workspace.document(fid).signature for fid in ids}, confirmation_method="automatic",
            warnings=list(dict.fromkeys(notes)),
            association_version=AMOUNT_DATE_VERSION if mode == "amount-date" else AUTO_LINK_VERSION,
            association_evidence=evidence, association_mode=mode,
            association_snapshot={d.file_id: dict(file_hash=d.file_hash, amount=str(_amount(d)),
                transaction_reference_time=d.values.get("transaction_reference_time", d.values.get("payment_time")),
                transaction_time_type=d.values.get("transaction_time_type"), invoice_date=d.values.get("invoice_date")) for d in [order, *matched]})
        workspace.groups.append(group)
        created.append(group.group_id)
    if created:
        workspace.revision += 1
    linked = {fid for group in workspace.groups if group.confirmed for fid in group.file_ids}
    for document in workspace.documents:
        if document.file_id in linked:
            continue
        if not document.active:
            reason = "来源失效，需要重新扫描"
        elif document.excluded:
            reason = "已人工排除，不参与自动关联"
        elif document.file_id in conflicts:
            reason = "同号发票金额或内容冲突，不能自动关联"
        elif document.effective_kind not in ("order", "invoice"):
            reason = "文档类型未确定为订单或发票"
        elif any(document.file_id in pair for pair in rejected):
            reason = "存在人工拒绝的匹配，已保留人工决定"
        elif not trusted_amount(document, "order_paid_amount" if document.effective_kind == "order" else "invoice_amount"):
            reason = "金额缺失或尚未核实，无法自动关联"
        else:
            reason = "没有同时满足金额、日期及唯一性要求的关联对象" if mode == "amount-date" else "没有同时满足订单号、金额、名称或规格及唯一性要求的关联对象"
        diagnostics.setdefault(document.file_id, [reason])
    workspace.association_diagnostics = {fid: list(dict.fromkeys(reasons)) for fid, reasons in diagnostics.items() if fid not in linked}
    workspace.association_summary = dict(created=len(created), **{
        "unmatched_" + kind: sum(d.active and not d.excluded and d.effective_kind == kind and d.file_id not in linked
                                 for d in workspace.documents) for kind in ("order", "invoice")})
    emit_progress("associate",len(orders),len(orders),callback=progress_callback)
    return created


def reassociate_all(workspace, progress_callback=None):
    """Explicitly rebuild relationships, retaining all manual field decisions."""
    from pathlib import Path
    from .review import save_workspace
    from .workflow import validate_roots
    validate_roots(Path(workspace.input_root), Path(workspace.output_root))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup = Path(workspace.output_root) / "关联备份" / f"复核工作区_{stamp}_{uuid.uuid4().hex[:6]}.json"
    save_workspace(workspace, backup, progress_callback=progress_callback)
    workspace.association_history.append(dict(timestamp=stamp, backup=str(backup),
        groups=[asdict(group) for group in workspace.groups], rejected=[list(pair) for pair in workspace.rejected]))
    # Group IDs change; preserve edited reimbursement metadata on stable files.
    for group in workspace.groups:
        metadata = workspace.business_metadata.get(group.group_id, {})
        for fid in group.file_ids:
            target = workspace.business_metadata.setdefault(fid, {})
            for key, value in metadata.items():
                target.setdefault(key, value)
    workspace.groups = []
    workspace.rejected = []
    workspace.revision += 1
    created = auto_link(workspace, progress_callback=progress_callback)
    linked = {fid for group in workspace.groups if group.confirmed for fid in group.file_ids}
    remaining = {kind: sum(d.active and not d.excluded and d.effective_kind == kind and d.file_id not in linked
                           for d in workspace.documents) for kind in ("order", "invoice")}
    return dict(created=created, unmatched=remaining, backup=str(backup))
