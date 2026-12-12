"""Business-only report. Review/audit information stays in separate files."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from order_date.source_links import excel_text, link_file
from .review import group_summary, save_workspace, verify_sources
from .sequence import sequence_entries
from .workflow import validate_roots

DEFAULT_COLUMNS = ["上传人", "日期", "开票日期", "发票类型", "实付款", "用途（必填）", "发票单号后四位"]
OPTIONAL_COLUMNS = ["序号", "发票价税合计", "订单号", "完整发票号码", "订单附件", "发票附件"]
ALL_COLUMNS = DEFAULT_COLUMNS + OPTIONAL_COLUMNS


def validate_settings(settings):
    columns = settings.get("columns", DEFAULT_COLUMNS)
    if not isinstance(columns, list) or not columns or any(c not in ALL_COLUMNS for c in columns) or len(set(columns)) != len(columns):
        raise ValueError("导出列不能为空、重复或包含非业务字段")
    type_layout = settings.get("type_layout", "separate")
    date_layout = settings.get("date_layout", "month")
    if type_layout not in ("separate", "mixed") or date_layout not in ("none", "month", "day"):
        raise ValueError("无效的附件类型布局或日期目录粒度")
    return dict(columns=list(columns), uploader=str(settings.get("uploader", "")), detailed=bool(settings.get("detailed", False)),
                type_layout=type_layout, date_layout=date_layout)


def _invoice_type(pages):
    for page in pages:
        text = "".join(b.normalized_text for b in page.blocks)
        text = re.sub(r"\s+", "", text)
        patterns = [
            (r"(?:增值税电子专用发票|电子发票[（(](?:增值税)?专用发票[）)])", "增值税电子专用发票"),
            (r"(?:增值税电子普通发票|电子发票[（(](?:增值税)?普通发票[）)])", "增值税电子普通发票"),
            (r"增值税专用发票", "增值税专用发票"), (r"增值税普通发票", "增值税普通发票"),
        ]
        for pattern, value in patterns:
            match = re.search(pattern, text)
            if match:
                return dict(value=value, page_index=page.page_index, evidence=match[0])
    return dict(value=None)


def supplement_invoice_types(workspace,progress_callback=None):
    """Supplemental display fields do not change field review or signatures."""
    from payment_info.pdf_text import read_pdf_text
    from order_date.cache_db import _page_from_json
    from task_progress import emit_progress
    documents=[d for d in workspace.documents if d.effective_kind=="invoice" and d.active and not d.excluded]
    emit_progress("supplement",0,len(documents),callback=progress_callback)
    connection = None
    try:
        if Path(workspace.cache_path).is_file():
            connection = sqlite3.connect(Path(workspace.cache_path).resolve().as_uri()+"?mode=ro", uri=True)
        for index,document in enumerate(documents,1):
            emit_progress("supplement",index-1,len(documents),document.paths[0],callback=progress_callback)
            if document.effective_kind != "invoice" or not document.active or document.excluded:
                continue
            old = workspace.supplemental_fields.get(document.file_id, {})
            if old.get("file_hash") == document.file_hash and old.get("rule") == "invoice-type-1":
                continue
            native = read_pdf_text(Path(document.paths[0]))
            found = _invoice_type(native)
            source = "pdf_text"
            if not found["value"] and connection:
                fingerprint = workspace.fingerprint
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='ocr_runtime_results'").fetchone():
                    selected = connection.execute("SELECT artifact_fingerprint FROM ocr_runtime_results WHERE file_hash=? AND base_fingerprint=?",
                                                   (document.file_hash, fingerprint)).fetchone()
                    if selected:
                        fingerprint = selected[0]
                pages = tuple(_page_from_json(r[0]) for r in connection.execute(
                    "SELECT ocr_payload_json FROM ocr_results WHERE file_hash=? AND engine_fingerprint=? ORDER BY page_index",
                    (document.file_hash, fingerprint)))
                found, source = _invoice_type(pages), "ocr"
            workspace.supplemental_fields[document.file_id] = dict(file_hash=document.file_hash, rule="invoice-type-1",
                invoice_type=found["value"], invoice_type_evidence={**found, "source":source})
    except (OSError, sqlite3.Error):
        # Missing supplementary data never substitutes a guessed invoice type.
        pass
    finally:
        if connection:
            connection.close()
    emit_progress("supplement",len(documents),len(documents),callback=progress_callback)


def business_rows(workspace, entries=None):
    settings = validate_settings(workspace.export_settings)
    summaries = {g.group_id: group_summary(workspace, g) for g in workspace.groups}
    result = []
    for entry in entries if entries is not None else sequence_entries(workspace):
        docs = [workspace.document(fid) for fid in entry.file_ids]
        orders = [d for d in docs if d.effective_kind == "order"]
        invoices = sorted((d for d in docs if d.effective_kind == "invoice"), key=lambda d: (d.values.get("invoice_date") or "", d.values.get("invoice_number") or "", d.file_id))
        metadata = workspace.business_metadata.get(entry.item_id, {})
        # Stable per-file overrides survive a newly established association.
        file_meta = [workspace.business_metadata.get(d.file_id, {}) for d in docs]
        uploaders = list(dict.fromkeys(m["uploader"] for m in file_meta if "uploader" in m))
        uploader = metadata.get("uploader", "、".join(uploaders) if uploaders else settings["uploader"])
        default_items = [item for d in invoices for item in (d.values.get("normalized_items") or d.values.get("items", []))]
        if not default_items:
            default_items = [item for d in orders for item in (d.values.get("normalized_items") or d.values.get("items", []))]
        purposes = list(dict.fromkeys(m["purpose"] for m in file_meta if "purpose" in m))
        purpose = metadata.get("purpose", "；".join(purposes) if purposes else "；".join(dict.fromkeys(default_items)))
        def date_value(d):
            return str(d.values.get("transaction_reference_time", d.values.get("payment_time")) or "")[:10]
        dates = [date_value(d) for d in orders]
        paid = [d.values.get("order_paid_amount") for d in orders]
        paid_value = Decimal(paid[0]) if len(paid) == 1 and paid[0] is not None else "\n".join(str(v) if v is not None else "" for v in paid) if paid else None
        amount = summaries.get(entry.item_id, {}).get("payment_amount") if len(docs)>1 else invoices[0].values.get("invoice_amount") if invoices else None
        numbers = [str(d.values.get("invoice_number") or "") for d in invoices]
        result.append(dict(item_id=entry.item_id, file_ids=entry.file_ids, values={
            "上传人":uploader, "日期":"\n".join(dates),
            "开票日期":"\n".join(str(d.values.get("invoice_date") or "") for d in invoices),
            "发票类型":"\n".join(str(d.values.get("invoice_type") or workspace.supplemental_fields.get(d.file_id, {}).get("invoice_type") or "") for d in invoices),
            "实付款":paid_value, "用途（必填）":purpose, "发票单号后四位":"\n".join(n[-4:] if len(n)>=4 else "" for n in numbers),
            "序号":entry.sequence, "发票价税合计":Decimal(amount) if amount is not None else None,
            "订单号":"\n".join(n for d in orders for n in d.values.get("order_numbers", [])),
            "完整发票号码":"\n".join(numbers), "订单附件":"", "发票附件":""}))
    return result


def export_business_report(workspace, directory=None, *, plan=None, operations=(),progress_callback=None):
    from task_progress import emit_progress
    verify_sources(workspace,progress_callback=progress_callback)
    settings = validate_settings(workspace.export_settings)
    if directory is None:
        _, output = validate_roots(Path(workspace.input_root), Path(workspace.output_root))
        directory = output / ("报销表_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f")+"_"+uuid.uuid4().hex[:6])
    else:
        _, output = validate_roots(Path(workspace.input_root), Path(workspace.output_root))
        directory = Path(directory)
        if not directory.resolve().is_relative_to(output):
            raise ValueError("报销表必须输出到结果目录内")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "报销顺序表.xlsx"
    if path.exists():
        raise FileExistsError("报销表已存在，不覆盖历史文件")
    rows = business_rows(workspace, plan.sequence if plan else None)
    write_business_workbook(workspace, path, rows, settings, plan=plan, operations=operations,
                            progress_callback=progress_callback)
    # Audit data is deliberately outside the clean workbook.
    (directory/"报销导出清单.json").write_text(json.dumps(dict(columns=settings["columns"], rows=[dict(item_id=r["item_id"],file_ids=r["file_ids"]) for r in rows], operations=list(operations)),ensure_ascii=False,indent=2),encoding="utf-8")
    save_workspace(workspace,progress_callback=progress_callback)
    return path


def write_business_workbook(workspace, path, rows, settings, *, plan=None, operations=(), progress_callback=None):
    """Write the same workbook without creating a workspace snapshot or audit sidecar."""
    from task_progress import emit_progress
    directory = Path(path).parent
    emit_progress("excel",0,len(rows)+1,callback=progress_callback)
    book = Workbook()
    sheet = book.active
    sheet.title = "报销顺序表"
    sheet.append(settings["columns"])
    for index,row in enumerate(rows,1):
        emit_progress("excel",index,len(rows)+1,row["item_id"],callback=progress_callback)
        sheet.append([float(row["values"][c]) if isinstance(row["values"][c], Decimal) else excel_text(row["values"][c]) for c in settings["columns"]])
        for c, label in enumerate(settings["columns"], 1):
            cell = sheet.cell(sheet.max_row, c)
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if label in ("实付款", "发票价税合计"):
                cell.number_format = "0.00"
            if label in ("日期", "开票日期") and isinstance(cell.value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", cell.value):
                cell.value = date.fromisoformat(cell.value)
                cell.number_format = "yyyy-mm-dd"
            if label in ("发票单号后四位", "完整发票号码", "序号"):
                cell.number_format = "@"
    # Optional links use business file names only, never hidden status columns.
    link_rows = []
    for row_index, row in enumerate(rows, 2):
        for kind, label in (("order", "订单附件"), ("invoice", "发票附件")):
            if label not in settings["columns"]:
                continue
            files = []
            for fid in row["file_ids"]:
                if workspace.document(fid).effective_kind != kind:
                    continue
                if plan is None:
                    files.extend(Path(p) for p in workspace.document(fid).paths if Path(p).is_file())
                else:
                    files.extend(directory / op["destination"] for op in operations if op["file_id"]==fid and op.get("status")=="COPIED" and (directory/op["destination"]).is_file())
            cell = sheet.cell(row_index, settings["columns"].index(label)+1)
            if len(files)==1:
                link_file(cell, files[0], files[0].name)
                cell.data_type = "s"
            elif files:
                link_rows.append((cell, files))
    if link_rows:
        from openpyxl.worksheet.hyperlink import Hyperlink
        index = book.create_sheet("附件")
        index.append(["序号", "附件"])
        for cell, files in link_rows:
            first = index.max_row+1
            for file in files:
                index.append([rows[cell.row-2]["values"]["序号"], None])
                link_file(index.cell(index.max_row,2), file, file.name)
                index.cell(index.max_row,2).data_type = "s"
            cell.value = "查看附件"
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'附件'!A{first}")
            cell.style = "Hyperlink"
    for ws in book:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.font = Font(bold=True,color="FFFFFF")
            cell.fill = PatternFill("solid",fgColor="24557A")
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top",wrap_text=True)
            def wrapped_lines(cell):
                width = 48 if ws.cell(1,cell.column).value=="用途（必填）" else 22
                return sum(max(1,math.ceil(sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in line)/(width-2))) for line in str(cell.value or "").split("\n"))
            ws.row_dimensions[row[0].row].height = min(409, max(30, 18*max(wrapped_lines(c) for c in row)))
        for index, cell in enumerate(ws[1],1):
            ws.column_dimensions[get_column_letter(index)].width = 48 if cell.value=="用途（必填）" else 22
    emit_progress("excel",0,0,"正在写入Excel文件",callback=progress_callback)
    book.save(path)
    emit_progress("excel",len(rows)+1,len(rows)+1,path,callback=progress_callback)
