from __future__ import annotations

import json
import re
import unicodedata

from order_date.candidate_extractor import extract_date_candidates
from order_date.models import OCRPage

from .item_dictionary import RESOURCES
from .models import PaymentFileResult, TimeCandidate


def rules():
    return json.loads((RESOURCES / "time_rules.json").read_text(encoding="utf-8"))


def label_match(text: str):
    config = rules()
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    # Only compare the label prefix, never arbitrary substrings in dates or product names.
    prefix = re.split(r"[:：]|20\d{2}", normalized, maxsplit=1)[0].strip("()（）")
    exact = [(kind, label, "exact") for kind in ("other", "payment", "purchase") for label in config[kind]
             if label == prefix]
    if exact:
        return max(exact, key=lambda value: len(value[1]))
    if len(prefix) < config["minimum_fuzzy_length"] or len(prefix) > 12:
        return None
    possible = []
    for kind in ("other", "payment", "purchase"):
        for label in config[kind]:
            if len(label) < config["minimum_fuzzy_length"]:
                continue
            if _one_edit(prefix, label):
                possible.append((kind, label, "fuzzy"))
    # A fuzzy label equally close to payment and other events is not payment evidence.
    if len({p[0] for p in possible}) != 1:
        return None
    return possible[0] if possible else None


def _one_edit(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(a))
    return a[index:] == b[index + 1:]


def extract_transactions(source, pages):
    from .extractor import _box, bounds, compact, relation
    candidates, evidence = [], []
    ambiguous = False
    for page in pages:
        blocks = tuple(sorted(page.blocks, key=lambda b: (round(bounds(b)[1] / max(1, bounds(b)[3] - bounds(b)[1])), bounds(b)[0])))
        labels = [(i, b, label_match(b.normalized_text)) for i, b in enumerate(blocks)]
        labels = [(i, b, match) for i, b, match in labels if match]
        raw = extract_date_candidates((OCRPage(page.page_index, blocks),))
        raw = tuple(c for c in raw if not any(c.normalized_datetime.date() == other.normalized_datetime.date()
                    and set(c.source_block_indexes) <= set(other.source_block_indexes) and len(c.raw_text) < len(other.raw_text) for other in raw))
        for candidate in raw:
            selected = [blocks[i] for i in candidate.source_block_indexes]
            if any(abs(bounds(b)[1] - bounds(selected[0])[1]) > max(1, bounds(b)[3] - bounds(b)[1]) * .6 for b in selected):
                continue
            if any(bounds(b)[0] - bounds(a)[2] > max(1, bounds(a)[3] - bounds(a)[1]) * 4 for a, b in zip(selected, selected[1:])):
                continue
            owners = []
            for index, label, match in labels:
                rel = (-1, 0) if index in candidate.source_block_indexes else relation(label, _box(selected))
                if rel is not None:
                    owners.append((rel, label, match))
            if not owners:
                continue
            owners.sort(key=lambda value: value[0])
            rel, owner, match = owners[0]
            if match[0] == "other":
                continue
            if any(o[0] == rel and o[2][0] != match[0] for o in owners[1:]):
                ambiguous = True
                continue
            label_text = compact(owner.normalized_text)
            if any(label in label_text and label not in match[1] for label in rules()["other"]):
                ambiguous = True
                continue
            precision = "second" if candidate.has_seconds else "minute" if ":" in candidate.raw_text else "date"
            value = candidate.normalized_datetime.date().isoformat() if precision == "date" else candidate.normalized_datetime.isoformat(timespec="seconds" if precision == "second" else "minutes")
            proof = f"第{page.page_index + 1}页：{owner.normalized_text} → {candidate.raw_text}（{match[2]}）"
            candidates.append(TimeCandidate(value, precision, page.page_index, proof,
                                            min(owner.confidence, candidate.ocr_confidence), candidate.corrected,
                                            match[0], match[1], match[2],
                                            tuple(_box(selected)), tuple(bounds(owner)),
                                            page.page_size, page.coordinate_space, page.rotation))
            evidence.append(proof)
    candidates = tuple({(c.value, c.precision, c.time_type): c for c in candidates}.values())
    payments = [c for c in candidates if c.time_type == "payment"]
    selected = payments or [c for c in candidates if c.time_type == "purchase"]
    chosen = selected[0] if len(selected) == 1 else None
    payment = payments[0] if len(payments) == 1 and payments[0].match_method == "exact" else None
    reasons = []
    if not selected:
        reasons.append("未识别到明确支付/付款时间或订购时间")
    if len(selected) > 1:
        reasons.append("存在多个同类型交易时间候选")
    if ambiguous:
        reasons.append("交易时间标签归属不明确")
    if chosen and chosen.precision == "date":
        reasons.append("缺少具体时间")
    if chosen and chosen.confidence < .85:
        reasons.append("交易时间OCR置信度不足")
    if chosen and chosen.corrected:
        reasons.append("交易时间包含OCR字符校正，需复核")
    if chosen and chosen.match_method == "fuzzy":
        reasons.append("时间标签为模糊匹配，需复核")
    numbers = []
    for page in pages:
        texts = [b.normalized_text for b in page.blocks]
        for i in range(len(texts)):
            numbers.extend(re.findall(r"订单(?:编号|号)\s*[:：]?\s*([0-9A-Za-z-]{8,})", "".join(texts[i:i + 2])))
    return PaymentFileResult(source.bx_id, source.relative_path, source.file_hash, "order",
                             payment_time=payment.value if payment else None,
                             time_precision=payment.precision if payment else None, time_candidates=candidates,
                             transaction_reference_time=chosen.value if chosen else None,
                             transaction_time_type=chosen.time_type if chosen else None,
                             transaction_time_precision=chosen.precision if chosen else None,
                             time_source_label=chosen.label if chosen else None,
                             time_match_method=chosen.match_method if chosen else None,
                             order_numbers=tuple(dict.fromkeys(numbers)), evidence=tuple(evidence),
                             review_reasons=tuple(reasons), status="NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED",
                             field_status={"payment_time": "AUTO_ACCEPTED" if payment and not reasons else "NEEDS_REVIEW",
                                           "transaction_reference_time": "NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED"})
