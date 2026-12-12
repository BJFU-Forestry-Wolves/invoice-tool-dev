"""Conservative, geometry-aware extraction of the amount actually paid."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from .extractor import bounds, relation

EXPLICIT = ("已扣款", "已支付", "实付总额", "实际支付总额", "实际支付金额", "实际付款金额", "实际付款", "实际支付", "实付金额", "合计实付", "实付款", "实付")
UNCERTAIN = ("先享后付", "应付款", "应付金额", "支付金额", "合计")
EXCLUDED = ("退款", "退还", "待付", "待支付", "待付款", "未付", "应付", "定金", "订金", "尾款", "优惠", "运费", "单价")
OTHER_LABELS = (*EXPLICIT, *UNCERTAIN, *EXCLUDED, "金额", "商品总价", "商品总额")
FOREIGN = r"USD|HKD|EUR|GBP|美元|港币|欧元|英镑|[$€£]"


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def _one_edit(a, b):
    if abs(len(a)-len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i+1:] == short for i in range(len(long)))


def label_match(text):
    text = normalize(text)
    text = re.sub(r"\((?:含运费|含税)\)", "", text)
    text = text.replace("(免运费)", "")
    if re.fullmatch(r"实付款?共减[¥￥]?\d+(?:\.\d{1,2})?元?", text):
        return text.split("共减")[0], "exact", ""
    refund = re.fullmatch(r"(实付(?:款|金额)?):?([¥￥]?\d+(?:\.\d{1,2})?元?)[,;]?退款:?([¥￥]?\d+(?:\.\d{1,2})?元?)", text)
    if refund:
        return refund[1], "refund", refund[2]
    if any(x in text for x in EXCLUDED):
        # An excluded label can be shown as a candidate only when it is
        # explicitly one of the uncertain totals, never as an actual payment.
        name = next((s for s in UNCERTAIN if text.startswith(s)), None)
        return (name, "uncertain", text[len(name):]) if name else None
    for name in (*EXPLICIT, *UNCERTAIN):
        if text.startswith(name):
            tail = text[len(name):]
            if tail and re.match(r"[\u4e00-\u9fff]", tail) and not tail.startswith("人民币"):
                continue
            return name, "exact" if name in EXPLICIT else "uncertain", tail
    prefix = re.split(r"[:：¥￥$€£\d(（]", text, maxsplit=1)[0]
    if len(prefix) >= 3:
        name = next((s for s in EXPLICIT if len(s) >= 4 and _one_edit(prefix, s)), None)
        if name:
            return prefix, "fuzzy", text[len(prefix):]
    return None


def _amounts(text):
    raw = unicodedata.normalize("NFKC", text)
    if re.search(r"\d\s+\d", raw):
        return []
    text = normalize(raw).lstrip(":：")
    text = re.sub(r"\((?:含运费|含税)\)", "", text)
    match = re.fullmatch(r"(?:人民币|CNY|RMB|USD|HKD|EUR|GBP|[¥￥$€£])?"
                         r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]{1,2})?"
                         r"(?:元|人民币|CNY|RMB|美元|港币|欧元|英镑)?", text, re.I)
    if not match:
        return []
    value = Decimal(match[1].replace(",", "") + (match[2] or ""))
    # Guard against overflow/quantization errors from long identifiers.
    if value > Decimal("999999999999.99"):
        return []
    return [(value.quantize(Decimal(".01")), match.span())]


def _total(text):
    if re.search(r"\d\s+\d", text):
        return None
    match = re.fullmatch(r":?(?:共减([¥￥]?[0-9.,]+元?))?合计:?([¥￥]?[0-9.,]+元?)[>›]?", normalize(text))
    if match and (not match[1] or _amounts(match[1])) and _amounts(match[2]):
        return match[2]


def extract_order_paid(pages):
    candidates = []
    unresolved = []
    for page in pages:
        labels = [(b, label_match(b.normalized_text)) for b in page.blocks]
        labels = [(b, m) for b, m in labels if m]
        for label, (name, method, tail) in labels:
            malformed = bool(re.search(r"\d\s+\d", label.normalized_text))
            total = _total(tail) if method == "exact" or name == "先享后付" else None
            inline = [] if malformed else _amounts(total or tail)
            targets = [((-1, 0), label, inline)] if inline else []
            # A label already containing a broken numeric value must not borrow
            # an unrelated neighboring amount to conceal that failure.
            invalid_inline = bool(re.search(r"\d", tail)) and not inline
            if not targets and not invalid_inline:
                for block in page.blocks:
                    segment = _total(block.normalized_text) if method == "exact" or name == "先享后付" else None
                    if block is label or (not segment and any(s in normalize(block.normalized_text) for s in OTHER_LABELS)):
                        continue
                    rel = relation(label, bounds(block))
                    if (segment or "共减" in normalize(label.normalized_text)) and (not rel or rel[0] != 0):
                        continue
                    amounts = _amounts(segment or block.normalized_text)
                    if rel is not None and amounts:
                        # A nearer monetary label owns this block. Equal owners
                        # are retained as ambiguous evidence, never auto accepted.
                        owners = [(relation(b, bounds(block)), b) for b in page.blocks
                                  if b is not block and any(s in normalize(b.normalized_text) for s in OTHER_LABELS)]
                        owners = [(r, b) for r, b in owners if r is not None]
                        if any(r < rel for r, b in owners if b is not label):
                            continue
                        targets.append((rel, block, amounts))
                if targets:
                    best = min(t[0] for t in targets)
                    targets = [t for t in targets if t[0] == best]
            if not targets and method != "uncertain":
                unresolved.append(f"第{page.page_index+1}页实付标签未找到可靠金额：{name}")
            for rel, block, amounts in targets:
                text = normalize(label.normalized_text + block.normalized_text)
                # Currency symbols can be separate OCR blocks next to the value.
                a, b, c, d = bounds(block)
                for unit in page.blocks:
                    if re.fullmatch(FOREIGN, normalize(unit.normalized_text), re.I):
                        x1, y1, x2, y2 = bounds(unit)
                        if min(d, y2) > max(b, y1) and max(a-x2, x1-c, 0) <= max(d-b, y2-y1) * 2:
                            text += normalize(unit.normalized_text)
                reasons = []
                if any("退款" in other.normalized_text and relation(label, bounds(other)) is not None
                       and relation(label, bounds(other))[0] == 0 for other in page.blocks if other is not label):
                    reasons.append("同行包含退款信息，需核实实际扣款")
                if name == "先享后付":
                    reasons.append("先享后付，需核实实际扣款")
                elif method == "refund":
                    reasons.append("实付和退款并存，需核实实际扣款")
                elif method != "exact":
                    reasons.append("实付款标签模糊匹配" if method == "fuzzy" else "标签未明确表示实际付款")
                if min(label.confidence, block.confidence) < .85:
                    reasons.append("实付款OCR置信度不足")
                if re.search(FOREIGN, text, re.I):
                    reasons.append("非人民币或币种不明确")
                owners = [b for b in page.blocks if b is not label and b is not block and
                          any(s in normalize(b.normalized_text) for s in OTHER_LABELS) and
                          relation(b, bounds(block)) == rel]
                if len(targets) > 1 or len(amounts) > 1 or owners:
                    reasons.append("实付款金额位置归属不明确")
                for amount, _ in amounts:
                    candidates.append(dict(value=str(amount), label=name, match_method=method,
                        original_text=block.normalized_text, label_text=label.normalized_text,
                        parse_method="total" if total or _total(block.normalized_text) else "amount",
                        page_index=page.page_index, bbox=list(bounds(block)), label_bbox=list(bounds(label)),
                        page_size=list(page.page_size) if page.page_size else None, coordinate_space=page.coordinate_space, rotation=page.rotation,
                        confidence=min(label.confidence, block.confidence), review_reasons=reasons,
                        evidence=f"第{page.page_index+1}页：{label.normalized_text}" +
                            (" → " + block.normalized_text if block is not label else "")))
    # Keep each location as evidence while choosing only a unique, explicit value.
    explicit = [c for c in candidates if c["match_method"] != "uncertain"]
    selected = explicit or candidates
    values = {c["value"] for c in selected}
    reasons = list(dict.fromkeys([*unresolved, *(r for c in selected for r in c["review_reasons"])]))
    if len(values) > 1:
        reasons.append("订单实付款存在不同金额候选")
    if not selected:
        reasons.append("未识别明确订单实付款")
    accepted = len(values) == 1 and bool(explicit) and not reasons
    if not accepted:
        for candidate in selected:
            candidate["review_reasons"] = list(dict.fromkeys([*candidate["review_reasons"], *reasons]))
    grouped = {}
    for candidate in candidates:
        key = (candidate["value"], candidate["match_method"])
        if key not in grouped:
            grouped[key] = {**candidate, "occurrences": []}
        grouped[key]["occurrences"].append(dict(candidate))
        grouped[key]["review_reasons"] = list(dict.fromkeys([
            *grouped[key]["review_reasons"], *candidate["review_reasons"]]))
    return dict(order_paid_amount=Decimal(next(iter(values))) if accepted else None,
                order_paid_candidates=list(grouped.values()), status="AUTO_ACCEPTED" if accepted else "NEEDS_REVIEW",
                review_reasons=reasons, evidence=[c["evidence"] for c in candidates])
