"""Concrete review descriptions shared by UI and reports; no OCR required."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ReviewIssue:
    code: str
    field: str
    severity: str
    title: str
    reason: str
    action: str
    processing_status: str = "PENDING"

    @property
    def description(self):
        prefix = {"CORRECTED": "已人工修正；原识别记录：", "CONFIRMED": "已人工确认，原来源差异保留："}.get(self.processing_status, "")
        return prefix + self.title + ("：" + self.reason if self.reason and self.reason != self.title else "")


def describe_reason(reason, field="", *, corrected=False, confirmed=False):
    reason = str(reason or "")
    title, code, severity = reason, "LEGACY_REVIEW_NOTE", "WARNING"
    action = "对照原件核对该字段，必要时修正后确认。"
    rules = [
        (("商品卡片归属不明确", "商品卡片价格或数量归属不明确", "商品卡片数量缺失"), "ORDER_CARD_AMBIGUOUS", "商品卡片归属不明确", "WARNING", "items"),
        (("商品标题疑似截断",), "ORDER_TITLE_TRUNCATED", "商品标题疑似截断", "WARNING", "items"),
        (("未提取到商品名称", "未提取到可信订单商品名称"), "ORDER_ITEMS_MISSING", "未提取到商品名称", "WARNING", "items"),
        (("来源失效", "来源已变化", "来源无效"), "SOURCE_INVALID", "来源失效，需要重新扫描", "ERROR", ""),
        (("OCR失败", "OCR辅助识别失败"), "OCR_FAILED", "OCR处理失败", "ERROR", "ocr"),
        (("同一发票号码", "同号发票"), "INVOICE_DUPLICATE", "发票号码重复或内容冲突", "ERROR", "invoice_number"),
        (("排序归属", "交叉归属", "多个合理顺序", "字符重叠"), "LAYOUT_AMBIGUOUS", "商品行排序归属不明确", "WARNING", "items"),
        (("不同金额候选", "多个金额", "实付金额存在冲突"), "PAID_CONFLICT", "实付款存在多个金额", "ERROR", "order_paid_amount"),
        (("标签未明确",), "PAID_LABEL_UNCERTAIN", "金额未明确表示已付款", "WARNING", "order_paid_amount"),
        (("实付款OCR置信度", "实付金额OCR置信度"), "PAID_LOW_CONFIDENCE", "实付款识别置信度不足", "WARNING", "order_paid_amount"),
        (("未识别明确订单实付款", "实付标签未找到可靠金额"), "PAID_MISSING", "未识别可靠实付款", "WARNING", "order_paid_amount"),
        (("实付款标签模糊",), "PAID_LABEL_FUZZY", "实付款标签疑似识别错字", "WARNING", "order_paid_amount"),
        (("非人民币",), "PAID_CURRENCY", "实付款币种需要确认", "WARNING", "order_paid_amount"),
        (("实付款金额位置",), "PAID_POSITION", "实付款与标签的归属不明确", "WARNING", "order_paid_amount"),
        (("PDF文本层与OCR商品", "商品名称冲突", "型号不一致"), "ITEM_SOURCE_CONFLICT", "商品名称来源冲突", "ERROR", "items"),
        (("缺少同位置OCR", "缺少OCR对照", "在OCR中缺失"), "ITEM_OCR_MISSING", "商品缺少对应OCR核验文字", "WARNING", "items"),
        (("字符或完整性", "长度不同"), "ITEM_TEXT_DIFFERENCE", "PDF与OCR商品文字不一致", "WARNING", "items"),
        (("商品名OCR置信度",), "ITEM_LOW_CONFIDENCE", "商品名称识别置信度不足", "WARNING", "items"),
        (("名称过短", "疑似残缺"), "ITEM_INCOMPLETE", "商品名称可能残缺", "WARNING", "items"),
        (("详见清单",), "ITEM_LIST_REQUIRED", "票面未列出具体商品", "WARNING", "items"),
        (("数量×单价",), "ITEM_ARITHMETIC", "商品行金额校验不一致", "WARNING", "items"),
        (("同类型交易时间",), "TIME_CONFLICT", "存在多个交易时间", "ERROR", "transaction_reference_time"),
        (("未识别明确支付",), "TIME_MISSING", "未识别交易参考时间", "WARNING", "transaction_reference_time"),
        (("缺少具体时间",), "TIME_DATE_ONLY", "交易时间只有日期", "WARNING", "transaction_reference_time"),
        (("时间标签为模糊",), "TIME_FUZZY", "交易时间标签疑似识别错字", "WARNING", "transaction_reference_time"),
        (("商品名称核验：存在疑点", "存在疑点"), "ITEM_REVIEW_REQUIRED", "商品名称缺少充分核验依据", "WARNING", "items"),
    ]
    for tokens, code_value, title_value, severity_value, default_field in rules:
        if any(token in reason for token in tokens):
            code, title, severity = code_value, title_value, severity_value
            field = field or default_field
            break
    if "PDF文本层与OCR" in reason and code == "LEGACY_REVIEW_NOTE":
        code, title, severity = "FIELD_SOURCE_CONFLICT", reason.split("，")[0], "ERROR"
        if not field:
            field = next((key for label, key in (("价税合计", "invoice_amount"), ("发票号码", "invoice_number"),
                ("销售方", "seller"), ("开票日期", "invoice_date")) if label in reason), "")
    if not title:
        code, title, severity = "FIELD_AVAILABLE", "字段可查看", "INFO"
    state = "CORRECTED" if corrected else "CONFIRMED" if confirmed else "PENDING"
    return ReviewIssue(code, field, severity, title, reason, action, state)


def document_review_issues(document, legacy=()):
    issues = []
    def add(reason, field=""):
        field = describe_reason(reason, field).field
        corrected = field in document.overrides or field == "items" and "normalized_items" in document.overrides
        issues.append(describe_reason(reason, field, corrected=corrected,
                                     confirmed=document.reviewed and document.active and not document.excluded))
    for row in document.values.get("item_rows", []):
        state = row.get("verification_status")
        if state in ("SUSPICIOUS", "SOURCE_CONFLICT"):
            reasons = row.get("verification_warnings") or ["商品名称冲突" if state == "SOURCE_CONFLICT" else "商品名称缺少充分核验依据"]
            for reason in reasons:
                add(reason, "items")
        repair = row.get("layout_repair") or {}
        if repair.get("status") == "NEEDS_REVIEW":
            add("商品行排序归属不明确：" + "；".join(repair.get("reasons", [])), "items")
    for candidate in document.values.get("order_paid_candidates", []):
        for reason in candidate.get("review_reasons", []):
            add(reason, "order_paid_amount")
    for field, comparison in document.values.get("field_comparisons", {}).items():
        pdf, ocr = comparison.get("pdf_text"), comparison.get("ocr")
        if pdf and ocr and pdf != ocr:
            label = {"invoice_amount":"价税合计", "invoice_number":"发票号码", "seller":"销售方", "invoice_date":"开票日期"}.get(field, field)
            add(f"PDF文本层与OCR{label}不一致：PDF={pdf}；OCR={ocr}", field)
    if document.effective_kind == "order" and document.field_status.get("order_paid_amount") == "NEEDS_REVIEW" and not document.values.get("order_paid_candidates"):
        add("未识别明确订单实付款", "order_paid_amount")
    for reason in [*document.warnings, *legacy]:
        if reason == "商品名称核验：存在疑点" and any(i.field == "items" for i in issues):
            continue
        add(reason)
    if not document.active:
        add("来源失效，需要重新扫描")
    if document.excluded:
        add("已排除，不纳入正式清单")
    unique = {(i.code, i.field, i.reason): i for i in issues}
    return sorted(unique.values(), key=lambda i: (i.processing_status != "PENDING", {"ERROR":0,"WARNING":1,"INFO":2}[i.severity], i.code))


def issue_summary(issues):
    if not issues:
        return "无识别异常"
    return issues[0].description + (f"（共{len(issues)}项）" if len(issues) > 1 else "")


def issues_payload(issues):
    return [asdict(issue) for issue in issues]
