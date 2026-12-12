from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from order_date.models import ExpenseRecord

from .models import AMOUNT_SOURCE, PaymentFileResult, PaymentSummary
from .pdf_layout import layout_report_text
from .review_issues import describe_reason


STATUS_LABELS = {"AUTO_ACCEPTED": "自动确认", "NEEDS_REVIEW": "待复核", "OCR_FAILED": "OCR失败"}
PRECISION_LABELS = {"date": "日期", "minute": "分钟", "second": "秒"}


def write_report(path: Path, records: tuple[ExpenseRecord, ...], files: tuple[PaymentFileResult, ...],
                 summaries: tuple[PaymentSummary, ...], scan_issues: list[dict], source_root: Path | None = None) -> Path:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "支付汇总"
    summary.append(["报销编号", "报销参考日期", "时间精度", "支付金额", "金额来源", "票面商品原文", "状态", "交易时间状态", "金额状态", "内容状态", "来源附件", "复核原因", "时间候选", "导入用途（仅对照）", "导入金额（仅对照）", "时间类型", "明确付款时间", "规范商品名称", "商品核验"])
    record_map = {r.bx_id.upper(): r for r in records}
    for row in summaries:
        record = record_map[row.bx_id.upper()]
        summary.append([row.bx_id, row.transaction_reference_time, row.transaction_time_precision,
                        float(row.payment_amount) if row.payment_amount is not None else None,
                        row.amount_source, "；".join(row.items), row.status,
                        row.field_status["transaction_reference_time"], row.field_status["payment_amount"], row.field_status["items"],
                        "\n".join(row.source_files), "；".join(row.review_reasons), "\n".join(row.time_candidates), record.purpose, record.amount,
                        {"payment":"付款时间", "purchase":"下单时间", "creation":"创建时间", "completion":"成交时间"}.get(row.transaction_time_type), row.payment_time,
                        "；".join(row.normalized_items), str(row.item_verification)])
    orders = workbook.create_sheet("订单识别明细")
    orders.append(["报销编号", "来源附件", "报销参考日期", "时间精度", "时间候选", "订单号", "状态", "复核原因", "证据", "错误代码", "规则版本", "时间类型", "原始标签", "匹配方法", "明确付款时间"])
    invoices = workbook.create_sheet("发票识别明细")
    invoices.append(["报销编号", "来源附件", "发票号码", "支付金额", "金额来源", "票面商品原文", "状态", "金额状态", "内容状态", "复核原因", "证据", "错误代码", "规则版本", "规范名称", "核验状态", "逐行核验证据"])
    invoices.cell(1, 17, "字段主要来源")
    invoices.cell(1, 18, "PDF/OCR字段对照")
    invoices.cell(1, 19, "排序状态")
    invoices.cell(1, 20, "排序依据")
    for column, label in enumerate(("订单实付款", "实付款状态", "实付款候选及定位"), 16):
        orders.cell(1, column, label)
    orders.cell(1, 19, "具体问题状态")
    for column, label in enumerate(("下单时间", "创建时间", "日期选择原因"), 25):
        orders.cell(1, column, label)
    for column, label in enumerate(("订单商品原文", "订单规范商品名称", "订单商品核验", "订单商品行证据", "订单商品具体问题"), 20):
        orders.cell(1, column, label)
    invoices.cell(1, 21, "具体问题状态")
    for row in files:
        specific = "\n".join(describe_reason(reason).description for reason in row.review_reasons) or "无识别异常"
        if row.kind == "order":
            orders.append([row.bx_id, row.source_file, row.transaction_reference_time, row.transaction_time_precision,
                           "\n".join(c.value for c in row.time_candidates), "；".join(row.order_numbers), row.status,
                           "；".join(row.review_reasons), "\n".join(row.evidence), row.error_code, row.rule_version,
                           {"payment":"付款时间", "purchase":"下单时间", "creation":"创建时间", "completion":"成交时间"}.get(row.transaction_time_type), row.time_source_label, row.time_match_method, row.payment_time,
                           float(row.order_paid_amount) if row.order_paid_amount is not None else None,
                           row.field_status.get("order_paid_amount"), str(row.order_paid_candidates), specific,
                           "；".join(row.items), "；".join(row.normalized_items), row.item_verification.get("label"), str(row.item_rows),
                           "；".join(dict.fromkeys([*row.item_verification.get("diagnostics", []),
                               *(reason for item in row.item_rows for reason in item.get("verification_warnings", []))])),
                           row.purchase_time, row.creation_time, row.reference_selection_reason])
        else:
            invoices.append([row.bx_id, row.source_file, row.invoice_number,
                             float(row.invoice_amount) if row.invoice_amount is not None else None,
                             AMOUNT_SOURCE, "；".join(row.items), row.status,
                             row.field_status.get("invoice_amount"), row.field_status.get("items"),
                             "；".join(row.review_reasons), "\n".join(row.evidence), row.error_code, row.rule_version,
                             "；".join(row.normalized_items), row.item_verification.get("label"), str(row.item_rows),
                             str(row.field_sources), str(row.field_comparisons),
                             "；".join((r.get("layout_repair") or {}).get("status", "UNAVAILABLE") for r in row.item_rows),
                             layout_report_text(row.item_rows), specific])
    review = workbook.create_sheet("待复核")
    review.append(["报销编号", "来源附件", "复核原因", "人工支付时间", "人工支付金额", "人工支付内容", "复核人", "备注"])
    for row in summaries:
        if row.status != "AUTO_ACCEPTED":
            review.append([row.bx_id, "\n".join(row.source_files), "\n".join(describe_reason(reason).description for reason in row.review_reasons)])
    for issue in scan_issues:
        review.append(["", issue["source_file"], issue["message"]])
    from order_date.source_links import SourceIndex, excel_text
    index = SourceIndex(workbook)
    source_map = {}
    for file in files:
        full_path = (source_root / file.source_file) if source_root else Path(file.source_file)
        if not full_path.is_absolute():
            continue
        entry = (file.file_hash, str(full_path.resolve()))
        source_map[file.source_file] = entry
        pages = [r.get("page_index", 0) + 1 for r in file.item_rows] + [c.page_index + 1 for c in file.time_candidates]
        pages += [c.get("page_index", 0) + 1 for c in file.order_paid_candidates]
        index.add(file.file_hash, [full_path], pages)
    for sheet, source_column in ((summary, 11), (orders, 2), (invoices, 2), (review, 2)):
        column = sheet.max_column + 1
        sheet.cell(1, column, "打开原件")
        for row in sheet.iter_rows(min_row=2):
            paths = str(row[source_column-1].value or "").splitlines()
            index.link(sheet.cell(row[0].row, column), [source_map[p] for p in paths if p in source_map])
    for sheet in workbook:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        status_columns = (7, 8, 9, 10) if sheet is summary else (7,) if sheet is orders else (7, 8, 9) if sheet is invoices else ()
        precision_column = 3 if sheet is summary else 4 if sheet is orders else None
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24557A")
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = excel_text(cell.value)
                    # OCR and CSV contents remain literal even if prefixed with '='.
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
            if any(cell.value == "NEEDS_REVIEW" for cell in row):
                for cell in row:
                    cell.fill = PatternFill("solid", fgColor="FFF2CC")
            for column in status_columns:
                cell = row[column - 1]
                cell.value = STATUS_LABELS.get(cell.value, cell.value)
            if precision_column:
                cell = row[precision_column - 1]
                cell.value = PRECISION_LABELS.get(cell.value, cell.value)
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 22 if column < 6 else 38
    for sheet in (summary, invoices):
        for cell in list(sheet.columns)[3][1:]:
            cell.number_format = "0.00"
    for cell in list(orders.columns)[15][1:]:
        cell.number_format = "0.00"
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path
