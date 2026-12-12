from __future__ import annotations
from payment_info.pdf_layout import layout_report_text

import hashlib
import json
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from order_date.hashing import sha256_path

from .models import KINDS, Workspace
from .review import document_issues, group_summary, invoice_duplicates, save_workspace, suggestions, verify_sources, linked_item_checks
from .workflow import validate_roots
from .sequence import SequenceEntry, sequence_entries
from payment_info.review_issues import document_review_issues, issues_payload


@dataclass(frozen=True)
class CopyOperation:
    file_id: str
    source_paths: list[str]
    destination: str
    sequence: str | None = None
    item_id: str | None = None
    inclusion: str = "未确认，待复核"


@dataclass(frozen=True)
class OrganizePlan:
    batch_dir: str
    workspace_token: str
    operations: list[CopyOperation]
    sequence: list[SequenceEntry] = field(default_factory=list)
    layout: dict = field(default_factory=dict)


def workspace_token(workspace: Workspace) -> str:
    return hashlib.sha256(json.dumps(workspace.payload(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def safe_component(value: str, limit: int = 70) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    if value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        value = "_" + value
    return (value[:limit].rstrip(" .") or "未命名")


def build_plan(workspace: Workspace, unmatched_folder: str | None = None, progress_callback=None) -> OrganizePlan:
    from task_progress import emit_progress
    from .business_export import validate_settings
    settings = validate_settings(workspace.export_settings)
    layout = {key:settings[key] for key in ("type_layout","date_layout")}
    validate_roots(Path(workspace.input_root), Path(workspace.output_root))
    verify_sources(workspace,progress_callback=progress_callback)
    batch = Path(workspace.output_root) / ("整理批次_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8])
    operations = []
    sequence = sequence_entries(workspace)
    numbered = {fid: entry for entry in sequence for fid in entry.file_ids}
    group_dates = {}
    for entry in sequence:
        orders = [workspace.document(fid) for fid in entry.file_ids if workspace.document(fid).effective_kind == "order"]
        if orders:
            dates = [d.values.get("transaction_reference_time",d.values.get("payment_time")) for d in orders]
            dates = [str(d)[:10] for d in dates if d]
            for fid in entry.file_ids:
                group_dates[fid] = min(dates) if dates else None
    counters = {}
    used = set()
    emit_progress("plan",0,len(workspace.documents),callback=progress_callback)
    for index, document in enumerate(workspace.documents,1):
        emit_progress("plan",index,len(workspace.documents),document.paths[0] if document.paths else document.file_id,callback=progress_callback)
        if not document.active or document.excluded:
            continue
        values, kind = document.values, document.effective_kind
        entry = numbered.get(document.file_id)
        date_value = values.get("transaction_reference_time", values.get("payment_time")) if kind == "order" else values.get("invoice_date") if kind == "invoice" else None
        if document.file_id in group_dates:
            date_value = group_dates[document.file_id]
        date_text = str(date_value)[:10] if date_value else "日期未知"
        month = date_text[:7] if date_value else "日期未知"
        folder = Path(KINDS[kind]) if layout["type_layout"] == "separate" else Path("附件")
        if layout["date_layout"] != "none":
            folder /= month if layout["date_layout"] == "month" else date_text
        identifier = values.get("invoice_amount") if kind == "invoice" else "-".join(values.get("order_numbers", []))
        detail = "-".join(values.get("normalized_items", values.get("items", []))) or values.get("merchant") or values.get("seller") or Path(document.paths[0]).stem
        if values.get("item_verification", {}).get("status") == "SOURCE_CONFLICT" and "normalized_items" not in document.overrides:
            detail = "商品待核对"
        short_id = document.file_id[:20]
        stem = "_".join((safe_component(date_text, 10), KINDS[kind], safe_component(str(identifier or "未知"), 30),
                         safe_component(detail, 40), short_id))
        filename = safe_component(stem, 150) + Path(document.paths[0]).suffix.lower()
        if entry:
            counter = (entry.sequence, kind)
            counters[counter] = counters.get(counter, 0) + 1
            stem = f"{entry.sequence}_{'订单' if kind == 'order' else '发票'}_{counters[counter]:02d}_" + stem
            filename = safe_component(stem, 150) + Path(document.paths[0]).suffix.lower()
        target = folder / filename
        if str(target).casefold() in used:
            target = folder / (safe_component(stem, 90) + "_" + document.file_hash + Path(document.paths[0]).suffix.lower())
        used.add(str(target).casefold())
        if len(str(batch / target)) > 245:
            raise ValueError("结果路径过长，请选择更短的输出目录")
        operations.append(CopyOperation(document.file_id, list(document.paths), str(target),
            entry.sequence if entry else None, entry.item_id if entry else None,
            entry.inclusion if entry else "未纳入正式清单：待复核或重复附件"))
    return OrganizePlan(str(batch), workspace_token(workspace), operations, sequence, layout)


def export_reports(workspace: Workspace, directory: Path | None = None, operations: list[dict] | None = None,
                   plan: OrganizePlan | None = None, progress_callback=None) -> Path:
    from task_progress import emit_progress
    emit_progress("excel",0,len(workspace.documents)+1,callback=progress_callback)
    _, output = validate_roots(Path(workspace.input_root), Path(workspace.output_root))
    verify_sources(workspace,progress_callback=progress_callback)
    if directory is None:
        validate_roots(Path(workspace.input_root), Path(workspace.output_root))
        directory = Path(workspace.output_root) / ("识别报告_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid.uuid4().hex[:6])
        directory.mkdir(parents=True, exist_ok=False)
    else:
        if not directory.resolve().is_relative_to(output):
            raise ValueError("报告目录须位于结果保存目录内")
        if (directory / "独立识别报告.xlsx").exists() or (directory / "识别结果.json").exists():
            raise FileExistsError("报告已存在，请使用新批次目录，未覆盖")
        directory.mkdir(parents=True, exist_ok=True)
    groups = [group_summary(workspace, g) for g in workspace.groups]
    proposed = suggestions(workspace)
    sequence = plan.sequence if plan is not None else sequence_entries(workspace)
    numbered = {fid: entry.sequence for entry in sequence for fid in entry.file_ids}
    structured = {d.file_id: document_review_issues(d, document_issues(workspace, d)) for d in workspace.documents}
    payload = {"workspace": workspace.payload(), "groups": groups,
               "suggestions": [asdict(s) for s in proposed], "operations": operations or [],
               "sequence": [asdict(entry) for entry in sequence],
               "layout": plan.layout if plan else {key:workspace.export_settings.get(key,default) for key,default in (("type_layout","separate"),("date_layout","month"))},
               "review_issues": {fid: issues_payload(issues) for fid, issues in structured.items()},
               "not_copied": [{"file_id":d.file_id, "reason":"来源失效" if not d.active else "已排除"}
                              for d in workspace.documents if not d.active or d.excluded]}
    (directory / "识别结果.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    save_workspace(workspace, directory / "复核工作区.json",progress_callback=progress_callback)
    book = Workbook()
    book.remove(book.active)
    headers = {
        "顺序清单": ["正式序号", "业务项编号", "文件编号", "确认状态", "具体问题", "报销参考日期（逐项）", "时间类型", "订单实付款（逐项，不合计）", "发票价税合计", "规范商品内容", "纳入依据", "附件清单", "复制状态", "打开整理附件", "打开原件"],
        "识别总览": ["文件编号", "来源文件", "类型", "状态", "报销参考日期", "发票金额", "票面商品原文", "商家/销售方", "问题", "人工修正", "时间类型", "规范名称", "核验状态"],
        "已确认业务组": ["业务组编号", "文件编号", "支付时间（逐项）", "支付金额", "金额来源", "商品/服务内容", "提示"],
        "匹配建议": ["订单文件编号", "发票文件编号", "排序分（非概率）", "建议依据", "缺失/冲突", "状态"],
        "订单明细": ["文件编号", "来源文件", "支付时间", "时间精度", "订单号", "订单实付（仅匹配）", "商家", "证据", "原始识别", "字段状态"],
        "发票明细": ["文件编号", "来源文件", "发票号码", "价税合计", "商品/服务内容", "销售方", "开票日期", "证据", "原始识别", "字段状态"],
        "待复核": ["文件编号", "来源文件", "问题", "页码分类"],
        "重复附件": ["文件编号/发票号码", "来源文件", "重复类型", "说明"],
    }
    headers["订单明细"][2] = "报销参考日期"
    headers["订单明细"] += ["时间类型", "原始时间标签", "匹配方法", "明确付款时间", "商品原文", "规范名称", "核验状态"]
    headers["发票明细"] += ["规范名称", "核验状态", "逐行来源证据", "已确认订单对照", "字段主要来源", "PDF/OCR字段对照", "排序状态", "排序依据"]
    headers["已确认业务组"][2] = "报销参考日期（逐项）"
    headers["已确认业务组"] += ["时间类型", "规范名称", "商品交叉核验"]
    headers["识别总览"] += ["订单实付款"]
    headers["订单明细"][5] = "订单实付款"
    headers["订单明细"] += ["实付款候选及定位", "实付款状态", "实付款复核原因", "下单时间", "创建时间", "日期选择原因"]
    for name in ("识别总览", "订单明细", "发票明细"):
        headers[name] += ["正式序号", "具体问题状态"]
    for name, columns in headers.items():
        book.create_sheet(name).append(columns)
    _write_sequence(book, workspace, sequence, directory, operations or [], structured)
    for index,document in enumerate(workspace.documents,1):
        emit_progress("excel",index,len(workspace.documents)+1,document.paths[0] if document.paths else document.file_id,callback=progress_callback)
        v = document.values
        status = "来源失效" if not document.active else "已排除" if document.excluded else "已确认" if document.reviewed else "待复核"
        problems = [i.description for i in structured[document.file_id]]
        paths = "\n".join(document.paths)
        book["识别总览"].append([document.file_id, paths, KINDS[document.effective_kind], status, v.get("transaction_reference_time", v.get("payment_time")),
                                  _numeric(v.get("invoice_amount")), "；".join(v.get("items", [])), v.get("merchant") or v.get("seller"),
                                  "；".join(problems), json.dumps(document.overrides, ensure_ascii=False),
                                  {"payment":"付款时间", "purchase":"下单时间", "creation":"创建时间", "completion":"成交时间"}.get(v.get("transaction_time_type")),
                                  "；".join(v.get("normalized_items", [])), v.get("item_verification", {}).get("label"), _numeric(v.get("order_paid_amount"))])
        if document.effective_kind in ("order", "mixed"):
            book["订单明细"].append([document.file_id, paths, v.get("transaction_reference_time", v.get("payment_time")), v.get("transaction_time_precision", v.get("time_precision")),
                                      "；".join(v.get("order_numbers", [])), _numeric(v.get("order_paid_amount")), v.get("merchant"),
                                      "\n".join(document.evidence), json.dumps(document.detected, ensure_ascii=False), json.dumps(document.field_status, ensure_ascii=False),
                                      v.get("transaction_time_type"), v.get("time_source_label"), v.get("time_match_method"), v.get("payment_time"),
                                      "；".join(v.get("items", [])), "；".join(v.get("normalized_items", [])), v.get("item_verification", {}).get("label"),
                                      json.dumps(v.get("order_paid_candidates", []), ensure_ascii=False),
                                      "MANUAL" if "order_paid_amount" in document.overrides else document.field_status.get("order_paid_amount"),
                                      "；".join(dict.fromkeys(r for c in v.get("order_paid_candidates", []) for r in c.get("review_reasons", []))),
                                      v.get("purchase_time"), v.get("creation_time"), v.get("reference_selection_reason")])
        if document.effective_kind in ("invoice", "mixed"):
            book["发票明细"].append([document.file_id, paths, v.get("invoice_number"), _numeric(v.get("invoice_amount")),
                                      "；".join(v.get("items", [])), v.get("seller"), v.get("invoice_date"), "\n".join(document.evidence),
                                      json.dumps(document.detected, ensure_ascii=False), json.dumps(document.field_status, ensure_ascii=False),
                                      "；".join(v.get("normalized_items", [])), v.get("item_verification", {}).get("label"),
                                      json.dumps(v.get("item_rows", []), ensure_ascii=False), json.dumps(linked_item_checks(workspace, document), ensure_ascii=False),
                                      json.dumps(v.get("field_sources", {}), ensure_ascii=False), json.dumps(v.get("field_comparisons", {}), ensure_ascii=False),
                                      "；".join((r.get("layout_repair") or {}).get("status", "UNAVAILABLE") for r in v.get("item_rows", [])),
                                      layout_report_text(v.get("item_rows", []))])
        if not document.reviewed or not document.active or document.excluded or document.file_id in {d.file_id for docs in invoice_duplicates(workspace).values() for d in docs}:
            book["待复核"].append([document.file_id, paths, "；".join(problems) or "尚未人工确认", json.dumps(document.page_types, ensure_ascii=False)])
        if len(document.paths) > 1:
            book["重复附件"].append([document.file_id, paths, "文件内容完全相同", "只识别并复制一次，保留全部来源"])
    for name in ("识别总览", "订单明细", "发票明细"):
        sheet = book[name]
        for row in list(sheet.rows)[1:]:
            fid = row[0].value
            sheet.cell(row[0].row, headers[name].index("正式序号")+1, numbered.get(fid))
            sheet.cell(row[0].row, headers[name].index("具体问题状态")+1,
                       "\n".join(i.description for i in structured[fid]) or "无识别异常")
    for number, documents in invoice_duplicates(workspace).items():
        book["重复附件"].append([number, "\n".join(p for d in documents for p in d.paths), "发票号码相同", "同号仅计一次；金额或内容冲突禁止确认"])
    for group in groups:
        if group["confirmed"]:
            book["已确认业务组"].append([group["group_id"], "\n".join(group["file_ids"]), "\n".join(group.get("transaction_reference_times", group["payment_times"])),
                                           _numeric(group["payment_amount"]), "发票价税合计", "；".join(group["items"]), "；".join(group["warnings"]),
                                           "；".join(group.get("transaction_time_types", [])), "；".join(group.get("normalized_items", [])), json.dumps(group.get("item_checks", []), ensure_ascii=False)])
    for suggestion in proposed:
        book["匹配建议"].append([suggestion.order_id, suggestion.invoice_id, suggestion.score, "；".join(suggestion.reasons),
                                  "；".join(suggestion.warnings), "已拒绝" if suggestion.state == "rejected" else "待确认"])
    for issue in workspace.scan_issues:
        book["待复核"].append(["", issue["source_file"], issue["message"]])
    from order_date.source_links import SourceIndex, excel_text
    index = SourceIndex(book)
    sources = {}
    for document in workspace.documents:
        sources[document.file_id] = [(document.file_id, p) for p in document.paths]
        pages = [r.get("page_index", 0) + 1 for r in document.values.get("item_rows", [])]
        pages += [r.get("page_index", 0) + 1 for r in document.values.get("time_candidates", [])]
        pages += [r.get("page_index", 0) + 1 for r in document.values.get("order_paid_candidates", [])]
        index.add(document.file_id, document.paths, pages)
    for name in ("识别总览", "已确认业务组", "订单明细", "发票明细", "待复核", "重复附件"):
        sheet = book[name]
        column = sheet.max_column + 1
        sheet.cell(1, column, "打开原件")
        for row in sheet.iter_rows(min_row=2):
            identity = row[0].value
            ids = str(row[1].value or "").splitlines() if name == "已确认业务组" else [identity]
            entries = [entry for fid in ids for entry in sources.get(fid, [])]
            if not entries and name == "重复附件":
                entries = [(d.file_id, p) for d in workspace.documents if d.values.get("invoice_number") == identity for p in d.paths]
            index.link(sheet.cell(row[0].row, column), entries)
    for row, entry in enumerate(sequence, 2):
        index.link(book["顺序清单"].cell(row, 15), [source for fid in entry.file_ids for source in sources.get(fid, [])])
    for name in ("识别总览", "订单明细", "发票明细"):
        sheet = book[name]
        column = headers[name].index("具体问题状态")+1
        for row in list(sheet.rows)[1:]:
            issues = structured.get(row[0].value, [])
            pending = [i for i in issues if i.processing_status == "PENDING"]
            color = "FDEAEA" if any(i.severity == "ERROR" for i in pending) else "FFF4DC" if pending else "EAF2F8"
            if issues:
                sheet.cell(row[0].row, column).fill = PatternFill("solid", fgColor=color)
    for sheet in book:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24557A")
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = excel_text(cell.value)
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(cell.value, float):
                    cell.number_format = "0.00"
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 32 if column > 1 else 24
    report = directory / "独立识别报告.xlsx"
    emit_progress("excel",0,0,"正在写入Excel文件",callback=progress_callback)
    book.save(report)
    emit_progress("excel",len(workspace.documents)+1,len(workspace.documents)+1,report,callback=progress_callback)
    return report


def _write_sequence(book, workspace, sequence, directory, operations, structured):
    from openpyxl.worksheet.hyperlink import Hyperlink
    from order_date.source_links import link_file
    manifest = book.create_sheet("整理附件索引")
    manifest.append(["正式序号", "文件编号", "文件名", "目标路径", "复制状态", "失败原因", "打开副本"])
    copied_rows = {}
    for operation in operations:
        target = directory / operation["destination"]
        copied = operation.get("status") == "COPIED" and target.is_file()
        manifest.append([operation.get("sequence"), operation["file_id"], target.name, str(target),
                         "已复制" if copied else "复制失败", operation.get("error"), None])
        if copied:
            link_file(manifest.cell(manifest.max_row, 7), target, "打开副本")
            copied_rows[operation["file_id"]] = manifest.max_row
    by_file = {op["file_id"]: op for op in operations}
    summaries = {g.group_id: group_summary(workspace, g) for g in workspace.groups}
    sheet = book["顺序清单"]
    for entry in sequence:
        docs = [workspace.document(fid) for fid in entry.file_ids]
        orders = [d for d in docs if d.effective_kind == "order"]
        invoices = [d for d in docs if d.effective_kind == "invoice"]
        def order_label(document):
            return "、".join(document.values.get("order_numbers", [])) or document.file_id
        times = "\n".join(order_label(d) + "：" + str(d.values.get("transaction_reference_time", d.values.get("payment_time")) or "未识别") for d in orders)
        paid = "\n".join(order_label(d) + "：" + str(d.values.get("order_paid_amount") if d.values.get("order_paid_amount") is not None else "未识别") for d in orders)
        types = "\n".join(order_label(d) + "：" + {"payment":"付款时间", "purchase":"下单时间", "creation":"创建时间", "completion":"成交时间"}.get(d.values.get("transaction_time_type", "payment"), "类型未知") for d in orders)
        amount = summaries.get(entry.item_id, {}).get("payment_amount") if len(docs) > 1 else invoices[0].values.get("invoice_amount") if invoices else None
        problems = list(dict.fromkeys(i.description for d in docs for i in structured[d.file_id]))
        if entry.item_id in summaries:
            problems += summaries[entry.item_id].get("warnings", [])
        states, names = [], []
        for document in docs:
            op = by_file.get(document.file_id)
            if op is None:
                states.append("未复制")
                names.extend(document.paths)
            else:
                names.append(op["destination"])
                states.append("已复制" if document.file_id in copied_rows else "复制失败：" + str(op.get("error") or "目标副本不存在"))
        sheet.append([entry.sequence, entry.item_id, "\n".join(entry.file_ids), "已人工确认", "\n".join(dict.fromkeys(problems)) or "无识别异常",
                      times, types, paid, _numeric(amount),
                      "；".join(dict.fromkeys(item for d in docs for item in d.values.get("normalized_items", d.values.get("items", [])))),
                      entry.inclusion, "\n".join(names), "\n".join(dict.fromkeys(states)), None, None])
        links = [copied_rows[fid] for fid in entry.file_ids if fid in copied_rows]
        if links:
            cell = sheet.cell(sheet.max_row, 14)
            cell.value = "查看整理附件索引"
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'整理附件索引'!A{min(links)}")
            cell.style = "Hyperlink"
    # Empty formal lists are intentional: suggestions never become confirmations.


def _numeric(value):
    return float(Decimal(value)) if value is not None else None


def execute_plan(workspace: Workspace, plan: OrganizePlan, progress_callback=None, *, simple=False, detailed=True) -> tuple[Path, list[dict]]:
    from task_progress import emit_progress
    verify_sources(workspace,progress_callback=progress_callback)
    if plan.workspace_token != workspace_token(workspace):
        raise ValueError("识别、复核或来源已变化，请重新生成整理预览")
    _, output = validate_roots(Path(workspace.input_root), Path(workspace.output_root))
    batch = Path(plan.batch_dir).resolve()
    if batch.parent != output or not batch.name.startswith("整理批次_"):
        raise ValueError("无效的整理批次目录")
    targets = set()
    for operation in plan.operations:
        target = (batch / operation.destination).resolve()
        if not target.is_relative_to(batch) or target == batch or str(target).casefold() in targets:
            raise ValueError("无效或重复的整理目标路径")
        targets.add(str(target).casefold())
        document = workspace.document(operation.file_id)
        if not document.active or document.excluded or operation.source_paths != document.paths:
            raise ValueError("整理计划与工作区来源不一致")
    batch.mkdir(parents=True, exist_ok=False)
    outcomes = []
    emit_progress("copy",0,len(plan.operations),callback=progress_callback)
    for index, operation in enumerate(plan.operations, 1):
        outcome = asdict(operation)
        target = batch / operation.destination
        temporary = target.with_name(target.name + ".part")
        created_temporary = False
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with Path(operation.source_paths[0]).open("rb") as source, temporary.open("xb") as dest:
                created_temporary = True
                shutil.copyfileobj(source, dest)
            if sha256_path(temporary) != workspace.document(operation.file_id).file_hash:
                raise OSError("复制过程中来源发生变化，副本校验失败")
            if target.exists():
                raise FileExistsError("目标文件已存在，未覆盖")
            temporary.rename(target)
            outcome.update(status="COPIED", error=None)
        except OSError as error:
            outcome.update(status="COPY_FAILED", error=str(error))
            if created_temporary:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    outcome["partial_file"] = str(temporary)
                    outcome["cleanup_error"] = str(cleanup_error)
        outcomes.append(outcome)
        # Persist after every copy, including failures, so interrupted runs remain traceable.
        (batch / "文件操作清单.json").write_text(json.dumps(outcomes, ensure_ascii=False, indent=2), encoding="utf-8")
        emit_progress("copy",index,len(plan.operations),operation.destination,callback=progress_callback,
                      failed=sum(o["status"]=="COPY_FAILED" for o in outcomes))
    if not outcomes:
        (batch / "文件操作清单.json").write_text("[]", encoding="utf-8")
    report = export_reports(workspace, batch, outcomes, plan=plan) if detailed else None
    if simple:
        from .business_export import export_business_report
        report = export_business_report(workspace, batch, plan=plan, operations=outcomes)
    if report is None:
        raise ValueError("至少选择一种报告")
    save_workspace(workspace,batch/"复核工作区.json",progress_callback=progress_callback)
    save_workspace(workspace,progress_callback=progress_callback)
    return report, outcomes
