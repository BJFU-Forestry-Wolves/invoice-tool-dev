from __future__ import annotations

import json
import re
import unicodedata
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from order_date.hashing import sha256_path

from .models import BusinessGroup, Document, KINDS, Suggestion, Workspace


def normalize_name(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value or "").casefold() if c.isalnum())


def save_workspace(workspace: Workspace, path: Path | None = None, progress_callback=None) -> Path:
    from task_progress import emit_progress
    emit_progress("save",0,1,callback=progress_callback)
    if path is None:
        from .workflow import validate_roots
        validate_roots(Path(workspace.input_root), Path(workspace.output_root))
    path = path or Path(workspace.output_root) / "复核工作区.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(workspace.payload(), ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    emit_progress("save",1,1,path,callback=progress_callback)
    return path


def invalidate_groups(workspace: Workspace, file_ids: set[str], reason: str) -> None:
    if file_ids:
        workspace.association_diagnostics.clear()
        workspace.association_summary.clear()
    for group in workspace.groups:
        if file_ids.intersection(group.file_ids):
            group.confirmed = False
            if reason not in group.warnings:
                group.warnings.append(reason)


def verify_sources(workspace: Workspace, progress_callback=None, *, file_ids: set[str] | None = None) -> set[str]:
    from task_progress import emit_progress
    documents = workspace.documents if file_ids is None else [d for d in workspace.documents if d.file_id in file_ids]
    emit_progress("verify",0,len(documents),callback=progress_callback)
    from .auto_link import association_version_valid
    for group in workspace.groups:
        if group.confirmed and group.confirmation_method == "automatic" and not association_version_valid(group):
            group.confirmed = False
            group.warnings.append("自动关联规则变化，需要重新判定")
    invalid = set()
    root = Path(workspace.input_root).resolve()
    for index, document in enumerate(documents,1):
        emit_progress("verify",index-1,len(documents),document.paths[0] if document.paths else document.file_id,callback=progress_callback)
        if not document.active:
            continue
        try:
            valid = bool(document.paths) and all((Path(p).resolve().is_relative_to(root) or p in document.relocated_paths) and
                                                 sha256_path(Path(p)) == document.file_hash for p in document.paths)
        except OSError:
            valid = False
        if not valid:
            # Missing paths can later be restored without revoking a valid human
            # decision. Changed bytes never qualify for this recovery snapshot.
            try:
                unchanged = all(not Path(p).exists() or sha256_path(Path(p)) == document.file_hash for p in document.paths)
            except OSError:
                unchanged = False
            if unchanged:
                document.source_recovery = dict(reviewed=document.reviewed,
                    groups=[g.group_id for g in workspace.groups if g.confirmed and document.file_id in g.file_ids])
            document.active = False
            document.reviewed = False
            if "来源已变化或缺失，请重新扫描并复核" not in document.warnings:
                document.warnings.append("来源已变化或缺失，请重新扫描并复核")
            invalid.add(document.file_id)
    if invalid:
        invalidate_groups(workspace, invalid, "来源变化，原确认已失效")
        workspace.revision += 1
    emit_progress("verify",len(documents),len(documents),callback=progress_callback)
    for group in workspace.groups:
        if group.confirmed and any(workspace.document(fid).signature != group.signatures.get(fid) for fid in group.file_ids):
            group.confirmed = False
            group.warnings.append("识别或人工修正发生变化，需重新确认")
    return invalid


def relocate_source(workspace: Workspace, file_id: str, path: Path) -> bool:
    """Explicit user relocation never substitutes different bytes for an old identity."""
    document = workspace.document(file_id)
    path = path.resolve()
    if sha256_path(path) != document.file_hash:
        document.source_recovery = {}
        document.active = False
        document.reviewed = False
        document.warnings.append("重新定位的文件内容不同，请重新扫描")
        invalidate_groups(workspace, {file_id}, "原件内容不同，旧确认失效")
        workspace.revision += 1
        return False
    old = list(document.paths)
    remaining = []
    for previous in old:
        try:
            if previous != str(path) and Path(previous).is_file() and sha256_path(Path(previous)) == document.file_hash:
                remaining.append(previous)
        except OSError:
            continue
    document.paths = [str(path)] + remaining
    document.relocated_paths = list(dict.fromkeys(document.relocated_paths + [str(path)]))
    document.history.append(dict(action="relocate", previous_paths=old, path=str(path)))
    document.active = True
    if document.source_recovery:
        document.reviewed = document.source_recovery.get("reviewed", False)
        for group in workspace.groups:
            if group.group_id in document.source_recovery.get("groups", []) and all(
                workspace.document(fid).active and workspace.document(fid).reviewed and
                workspace.document(fid).signature == group.signatures.get(fid) for fid in group.file_ids):
                group.confirmed = True
                group.warnings = [w for w in group.warnings if w != "来源变化，原确认已失效"]
        document.source_recovery = {}
    document.warnings = [w for w in document.warnings if w not in ("来源已变化或缺失，请重新扫描并复核", "重新定位的文件内容不同，请重新扫描")]
    workspace.revision += 1
    return True


def load_workspace(path: Path, verify: bool = True) -> Workspace:
    workspace = Workspace.from_payload(json.loads(path.read_text(encoding="utf-8")))
    ids = [d.file_id for d in workspace.documents]
    if len(ids) != len(set(ids)) or any(fid not in ids for g in workspace.groups for fid in g.file_ids):
        raise ValueError("复核工作区的文件关联无效")
    assigned = [fid for g in workspace.groups if g.confirmed for fid in g.file_ids]
    if len(assigned) != len(set(assigned)):
        raise ValueError("同一附件不能属于多个已确认业务组")
    for document in workspace.documents:
        validate_edits(document.overrides)
    if verify:
        verify_sources(workspace)
    return workspace


def validate_edits(changes: dict) -> dict:
    allowed = {"kind", "payment_time", "time_precision", "invoice_amount", "items", "invoice_number", "order_numbers",
               "order_paid_amount", "merchant", "seller", "invoice_date", "transaction_reference_time", "transaction_time_type",
               "transaction_time_precision", "time_match_method", "normalized_items"}
    if set(changes) - allowed:
        raise ValueError("包含不支持的修正字段")
    result = dict(changes)
    if result.get("transaction_time_type") not in (None, "", "payment", "purchase", "creation", "completion"):
        raise ValueError("交易时间类型无效，请选择日期来源")
    if "transaction_reference_time" in result:
        parsed = validate_edits({"payment_time": result["transaction_reference_time"]})
        result["transaction_reference_time"] = parsed["payment_time"]
        result["transaction_time_precision"] = parsed["time_precision"]
        if parsed["payment_time"] and not result.get("transaction_time_type"):
            raise ValueError("修改交易参考时间时必须指定原始时间类型")
        if result.get("transaction_time_type") == "payment":
            result["payment_time"], result["time_precision"] = parsed["payment_time"], parsed["time_precision"]
        result["time_match_method"] = "manual"
    if "kind" in result and result["kind"] not in KINDS:
        raise ValueError("未知文档类型")
    for key in ("invoice_amount", "order_paid_amount"):
        if key not in result:
            continue
        if result[key] is None or str(result[key]).strip() == "":
            result[key] = None
            continue
        try:
            number = Decimal(str(result[key]))
        except InvalidOperation as exc:
            raise ValueError("金额格式无效") from exc
        if not number.is_finite() or number != number.quantize(Decimal(".01")):
            raise ValueError("金额须为最多两位小数的有限数值")
        result[key] = format(number, ".2f")
    if "payment_time" in result:
        value = str(result["payment_time"] or "").strip().replace(" ", "T")
        if not value:
            result["payment_time"] = None
            result["time_precision"] = None
        else:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?)?", value):
                raise ValueError("支付时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")
            datetime.fromisoformat(value)
            result["payment_time"] = value
            result["time_precision"] = "date" if len(value) == 10 else "minute" if len(value) == 16 else "second"
    if "invoice_date" in result:
        result["invoice_date"] = str(result["invoice_date"] or "").strip() or None
        if result["invoice_date"]:
            date.fromisoformat(result["invoice_date"])
    for key in ("items", "order_numbers", "normalized_items"):
        if key in result and (not isinstance(result[key], list) or not all(isinstance(v, str) for v in result[key])):
            raise ValueError("项目和订单号必须为文本列表")
    return result


def edit_document(workspace: Workspace, file_id: str, changes: dict) -> None:
    document = workspace.document(file_id)
    changes = dict(changes)
    restore = changes.pop("restore_reference", False)
    if not isinstance(restore, bool) or (restore and set(changes) & {"transaction_reference_time", "transaction_time_type", "payment_time"}):
        raise ValueError("交易时间类型冲突")
    if "transaction_time_type" in changes and "transaction_reference_time" not in changes:
        raise ValueError("修改交易参考时间时必须提供日期")
    changes = validate_edits(changes)
    if changes.get("kind", document.effective_kind) != document.effective_kind:
        raise ValueError("文档类型变更须使用重新提取，以免保留错误类型的字段")
    if restore:
        for key in ("transaction_reference_time", "transaction_time_type", "transaction_time_precision",
                    "time_match_method", "payment_time", "time_precision"):
            document.overrides.pop(key, None)
    document.overrides.update(changes)
    document.reviewed = False
    invalidate_groups(workspace, {file_id}, "字段已修正，需重新确认关联")
    workspace.rejected = [pair for pair in workspace.rejected if file_id not in pair]
    workspace.revision += 1


def invoice_duplicates(workspace: Workspace) -> dict[str, list[Document]]:
    grouped = {}
    for document in workspace.documents:
        number = document.values.get("invoice_number")
        if document.active and not document.excluded and document.effective_kind == "invoice" and number:
            grouped.setdefault(number, []).append(document)
    return {number: docs for number, docs in grouped.items() if len(docs) > 1}


def conflict_ids(workspace: Workspace) -> set[str]:
    return {d.file_id for docs in invoice_duplicates(workspace).values()
            if len({(d.values.get("invoice_amount"), tuple(d.values.get("items", []))) for d in docs}) > 1 for d in docs}


def document_issues(workspace: Workspace, document: Document) -> list[str]:
    reasons = list(document.warnings)
    current = any(g.confirmed and document.file_id in g.file_ids for g in workspace.groups)
    if not current:
        reasons.extend(workspace.association_diagnostics.get(document.file_id, []))
    if not current and any(document.file_id in g.file_ids and not g.confirmed and
                           not any("用户已解除关联" in warning for warning in g.warnings) for g in workspace.groups):
        reasons.append("原业务组确认已失效，请重新确认业务组，或解除关联后单独确认")
    if document.file_id in conflict_ids(workspace):
        reasons.append("同一发票号码金额或内容冲突")
    if not document.active:
        reasons.append("来源无效")
    if document.excluded:
        reasons.append("已排除，不计入汇总")
    for check in linked_item_checks(workspace, document):
        if check["status"] in ("SUSPICIOUS", "SOURCE_CONFLICT"):
            reasons.append(check["message"])
    return list(dict.fromkeys(reasons))


def linked_item_checks(workspace: Workspace, document: Document) -> list[dict]:
    if document.effective_kind != "invoice":
        return []
    from payment_info.item_dictionary import normalize_item
    checks = []
    for group in workspace.groups:
        if not group.confirmed or document.file_id not in group.file_ids:
            continue
        members = [workspace.document(fid) for fid in group.file_ids]
        if not all(d.active and d.reviewed and group.signatures.get(d.file_id) == d.signature for d in members):
            continue
        orders = [d for d in members if d.effective_kind == "order"]
        order_names = [normalize_item(text)[0] for d in orders for text in d.values.get("items", [])]
        joined = normalize_name(" ".join(order_names))
        for text in document.values.get("normalized_items", document.values.get("items", [])):
            canonical = normalize_name(normalize_item(text)[0])
            models = set(re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{1,}[A-Za-z0-9-]*\d[A-Za-z0-9-]*", text))
            order_models = set(re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{1,}[A-Za-z0-9-]*\d[A-Za-z0-9-]*", " ".join(order_names)))
            if models and order_models and not {m.casefold() for m in models} <= {m.casefold() for m in order_models}:
                state, message = "SOURCE_CONFLICT", "已确认关联中订单与发票商品型号不一致"
            elif canonical and canonical in joined:
                state, message = "MULTI_SOURCE_CONSISTENT", "已确认关联的订单商品与发票名称相符"
            else:
                state, message = "SUSPICIOUS", "订单商品信息缺失或不足以核验发票名称，未补造型号"
            checks.append(dict(status=state, message=message, invoice_text=text, order_text=order_names,
                               group_id=group.group_id, source="confirmed_order"))
    return checks


def confirm_documents(workspace: Workspace, file_ids: list[str], *, full_source_check: bool = True) -> None:
    verify_sources(workspace, file_ids=None if full_source_check else set(file_ids))
    conflicts = conflict_ids(workspace)
    documents = [workspace.document(fid) for fid in file_ids]
    if any(not d.active or d.excluded or d.file_id in conflicts or d.effective_kind in ("mixed", "unknown") for d in documents):
        raise ValueError("包含来源无效、已排除、同号冲突或类型未明确的文件，请先处理")
    for document in documents:
        document.reviewed = True
    workspace.revision += 1


def confirm_all_documents(workspace: Workspace, progress_callback=None) -> dict:
    """Confirm fields across the workspace, without accepting relationships."""
    from task_progress import emit_progress
    verify_sources(workspace, progress_callback=progress_callback)
    conflicts = conflict_ids(workspace)
    result = dict(confirmed=0, already_confirmed=0, skipped=[])
    total = len(workspace.documents)
    emit_progress("confirm_all", 0, total, callback=progress_callback)
    for index, document in enumerate(workspace.documents, 1):
        reasons = []
        if not document.active:
            reasons.append("来源失效，需要重新扫描")
        if document.excluded:
            reasons.append("已人工排除")
        if document.effective_kind not in ("order", "invoice"):
            reasons.append("混合文档或文档类型未确定")
        if document.file_id in conflicts:
            reasons.append("同号发票金额或内容冲突")
        if document.field_status.get("ocr") == "OCR_FAILED":
            reasons.append("OCR 识别失败")
        if reasons:
            result["skipped"].append(dict(file_id=document.file_id, source_files=list(document.paths), reasons=reasons))
        elif document.reviewed:
            result["already_confirmed"] += 1
        else:
            document.reviewed = True
            result["confirmed"] += 1
        emit_progress("confirm_all", index, total, document.paths[0] if document.paths else document.file_id,
                      callback=progress_callback)
    if result["confirmed"]:
        workspace.revision += 1
    return result


def set_excluded(workspace: Workspace, file_ids: list[str], excluded: bool) -> None:
    for file_id in file_ids:
        document = workspace.document(file_id)
        document.excluded = excluded
        document.reviewed = False
    invalidate_groups(workspace, set(file_ids), "附件排除状态变化，需重新确认")
    workspace.revision += 1


def create_group(workspace: Workspace, file_ids: list[str]) -> BusinessGroup:
    ids = list(dict.fromkeys(file_ids))
    if len(ids) < 2:
        raise ValueError("请至少选择一份订单及一份发票")
    documents = [workspace.document(fid) for fid in ids]
    if {d.effective_kind for d in documents} != {"order", "invoice"}:
        raise ValueError("业务组必须包含订单和发票，混合文档须先指定类型")
    occupied = {fid for g in workspace.groups if g.confirmed for fid in g.file_ids}
    if occupied.intersection(ids):
        raise ValueError("附件已属于已确认业务组，请先解除关联")
    selected_numbers = {d.values.get("invoice_number") for d in documents if d.effective_kind == "invoice"} - {None, ""}
    existing_numbers = {workspace.document(fid).values.get("invoice_number") for fid in occupied}
    if selected_numbers.intersection(existing_numbers):
        raise ValueError("同一发票号码已计入其他已确认业务组，禁止重复计入")
    confirm_documents(workspace, ids)
    group = BusinessGroup("G-" + uuid.uuid4().hex[:12], ids, {d.file_id: d.signature for d in documents})
    workspace.groups.append(group)
    workspace.revision += 1
    return group


def unlink_groups(workspace: Workspace, file_ids: list[str]) -> None:
    for group in workspace.groups:
        if group.confirmed and group.confirmation_method == "automatic" and set(file_ids).intersection(group.file_ids):
            orders = [fid for fid in group.file_ids if workspace.document(fid).effective_kind == "order"]
            invoices = [fid for fid in group.file_ids if workspace.document(fid).effective_kind == "invoice"]
            for order in orders:
                for invoice in invoices:
                    if [order, invoice] not in workspace.rejected:
                        workspace.rejected.append([order, invoice])
    invalidate_groups(workspace, set(file_ids), "用户已解除关联")
    workspace.revision += 1


def reject_suggestion(workspace: Workspace, order_id: str, invoice_id: str) -> None:
    pair = [order_id, invoice_id]
    if pair not in workspace.rejected:
        workspace.rejected.append(pair)
        workspace.association_diagnostics.clear()
        workspace.association_summary.clear()
        workspace.revision += 1


def trusted_amount(document: Document, field: str) -> bool:
    return document.values.get(field) is not None and (
        field in document.overrides or document.reviewed or
        document.field_status.get(field) == "AUTO_ACCEPTED")


def suggestions(workspace: Workspace) -> list[Suggestion]:
    occupied = {fid for g in workspace.groups if g.confirmed for fid in g.file_ids}
    docs = [d for d in workspace.documents if d.active and not d.excluded and d.file_id not in occupied]
    invoices = [d for d in docs if d.effective_kind == "invoice"]
    result = []
    conflicts = conflict_ids(workspace)
    for order in (d for d in docs if d.effective_kind == "order"):
        candidates = []
        for invoice in invoices:
            a, b = order.values, invoice.values
            reasons, warnings, score = [], [], 0
            shared = set(a.get("order_numbers", [])) & set(b.get("order_numbers", []))
            if shared:
                score += 100
                reasons.append("共同订单号：" + "、".join(sorted(shared)))
            paid, amount = a.get("order_paid_amount"), b.get("invoice_amount")
            if trusted_amount(order, "order_paid_amount") and trusted_amount(invoice, "invoice_amount"):
                if Decimal(paid) == Decimal(amount):
                    score += 40
                    reasons.append("订单实付与发票价税合计一致")
                else:
                    warnings.append("订单实付与发票金额不同，可能为多票业务")
            else:
                warnings.append("缺少已核实的订单实付款或发票金额")
            if not score:
                continue
            merchant, seller = normalize_name(a.get("merchant")), normalize_name(b.get("seller"))
            if merchant and merchant == seller:
                score += 30
                reasons.append("商家与销售方名称一致（仅字符归一化）")
            elif not merchant or not seller:
                warnings.append("商家或销售方名称缺失")
            else:
                warnings.append("商家与销售方名称不同")
            order_items = normalize_name(" ".join(a.get("items", [])))
            invoice_terms = [normalize_name(re.sub(r"^\*[^*]+\*", "", item)) for item in b.get("items", [])]
            if order_items and any(len(term) >= 2 and term in order_items for term in invoice_terms):
                score += 10
                reasons.append("项目名称存在相同内容")
            if invoice.file_id in conflicts:
                warnings.append("同号发票内容冲突，不能确认")
            if not a.get("transaction_reference_time", a.get("payment_time")):
                warnings.append("交易参考时间缺失")
            candidates.append(Suggestion(order.file_id, invoice.file_id, score, reasons, warnings,
                                         "rejected" if [order.file_id, invoice.file_id] in workspace.rejected else "pending"))
        result.extend(sorted(candidates, key=lambda c: (-c.score, c.invoice_id))[:3])
    return result


def group_summary(workspace: Workspace, group: BusinessGroup) -> dict:
    documents = [workspace.document(fid) for fid in group.file_ids]
    reasons = list(group.warnings)
    valid = group.confirmed and all(d.active and not d.excluded and (d.reviewed or group.confirmation_method == "automatic") and
                                     group.signatures.get(d.file_id) == d.signature for d in documents)
    numbers = {d.values.get("invoice_number") for d in documents if d.effective_kind == "invoice"} - {None, ""}
    other_numbers = {workspace.document(fid).values.get("invoice_number")
                     for other in workspace.groups if other.confirmed and other.group_id != group.group_id
                     for fid in other.file_ids if workspace.document(fid).effective_kind == "invoice"}
    if numbers.intersection(other_numbers):
        valid = False
        reasons.append("同号发票出现在多个业务组，禁止重复计入")
    if not valid:
        return dict(group_id=group.group_id, confirmed=False, file_ids=group.file_ids,
                    payment_times=[], payment_amount=None, items=[], warnings=reasons + ["关联未确认或已失效"])
    invoices = [d for d in documents if d.effective_kind == "invoice"]
    unique = {}
    complete = bool(invoices) and not any(d.file_id in conflict_ids(workspace) for d in invoices)
    for document in invoices:
        values = document.values
        number = values.get("invoice_number")
        unique[number or document.file_id] = values
        complete &= values.get("invoice_amount") is not None
    amount = sum((Decimal(v["invoice_amount"]) for v in unique.values()), Decimal("0")) if complete else None
    if amount is None:
        reasons.append("发票金额缺失或冲突，不输出部分合计")
    times = list(dict.fromkeys(d.values["payment_time"] for d in documents if d.effective_kind == "order" and d.values.get("payment_time")))
    reference_times = list(dict.fromkeys(d.values.get("transaction_reference_time", d.values.get("payment_time")) for d in documents
                                        if d.effective_kind == "order" and d.values.get("transaction_reference_time", d.values.get("payment_time"))))
    # Missing transaction times have no type; don't invent a payment label or
    # pass None through to report string joins. Legacy payment timestamps retain
    # their existing payment default.
    reference_types = list(dict.fromkeys(
        time_type for d in documents if d.effective_kind == "order"
        if (time_type := d.values.get("transaction_time_type", "payment" if d.values.get("payment_time") else None))
    ))
    if len(reference_times) > 1:
        reasons.append("包含多个报销参考日期，逐项保留")
    orders = [d for d in documents if d.effective_kind == "order"]
    if any(not d.values.get("transaction_reference_time", d.values.get("payment_time")) for d in orders):
        reasons.append("部分订单缺少报销参考日期")
    if any(not v.get("items") for v in unique.values()):
        reasons.append("部分发票缺少商品/服务名称")
    if amount is not None and len(orders) == 1 and trusted_amount(orders[0], "order_paid_amount"):
        if Decimal(orders[0].values["order_paid_amount"]) != amount:
            reasons.append("订单实付款与发票价税合计不同，请核对")
    return dict(group_id=group.group_id, confirmed=True, file_ids=group.file_ids, payment_times=times,
                payment_amount=str(amount) if amount is not None else None,
                transaction_reference_times=reference_times, transaction_time_types=reference_types,
                items=[item for v in unique.values() for item in v.get("items", [])], warnings=reasons,
                normalized_items=[item for v in unique.values() for item in v.get("normalized_items", v.get("items", []))],
                item_checks=[check for d in invoices for check in linked_item_checks(workspace, d)],
                amount_source="发票价税合计")
