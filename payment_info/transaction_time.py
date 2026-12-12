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
    if prefix in ("下单时间", "下单日期"):
        return "purchase", prefix, "exact"
    if prefix in ("订单创建时间", "创建时间"):
        return "creation", prefix, "exact"
    if prefix in ("成交时间", "拼单成功时间", "拼单时间"):
        return "completion", prefix, "exact"
    if any(word in prefix for word in ("截止", "预计", "物流", "退款", "售后", "活动", "发货", "收货", "开票", "未付款", "未支付")):
        return "other", prefix, "exact"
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
    from dataclasses import asdict, replace
    from .reference import select, rank, reliable
    from .order_regions import anchors
    numbers = list(dict.fromkeys(a["number"] for a in anchors(pages)))
    candidates, evidence = [], []
    ambiguous = False
    for page in pages:
        blocks = tuple(sorted(page.blocks, key=lambda b: (round(bounds(b)[1] / max(1, bounds(b)[3] - bounds(b)[1])), bounds(b)[0])))
        labels = [(i, b, label_match(b.normalized_text)) for i, b in enumerate(blocks)]
        labels = [(i, b, match) for i, b, match in labels if match]
        def split_time(t):
            t = re.sub(r"(\d{4}年\d{1,2}月\d{1,2}日)(\d{1,2}:\d{2})", r"\1 \2", t)
            return re.sub(r"(\d{4}[-./]\d{2}[-./]\d{2})(\d{2}:\d{2})", r"\1 \2", t)
        parsed = tuple(replace(b, text=split_time(b.text), normalized_text=split_time(b.normalized_text)) for b in blocks)
        raw = extract_date_candidates((OCRPage(page.page_index, parsed),))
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
            if match[1] == "创建时间" and not any("订单" in b.normalized_text for b in blocks):
                continue
            if any(o[0] == rel and o[2][0] != owners[0][2][0] for o in owners[1:]):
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
    occurrences = tuple(candidates)
    unique = {}
    for c in sorted(occurrences, key=lambda x: rank(asdict(x))):
        unique[c.value, c.time_type] = c
    candidates = tuple(unique.values())
    reference, status = select([asdict(c) for c in candidates], ambiguous=ambiguous, multiple=len(numbers)>1)
    reasons = [] if status == "AUTO_ACCEPTED" else [reference["reference_selection_reason"]]
    def actual(kind):
        group = [c for c in candidates if c.time_type == kind and c.match_method == "exact"]
        if len(numbers) <= 1 and len({c.value[:10] for c in group}) == 1:
            return max(group, key=lambda c: rank(asdict(c)))
    payment, purchase = actual("payment"), actual("purchase")
    creation = actual("creation")
    return PaymentFileResult(source.bx_id, source.relative_path, source.file_hash, "order",
                             purchase_time=purchase.value if purchase else None,
                             payment_time=payment.value if payment else None,
                             time_precision=payment.precision if payment else None, time_candidates=occurrences if len(set(numbers)) > 1 else candidates,
                             **reference, time_ambiguous=ambiguous, creation_time=creation.value if creation else None,
                             order_numbers=tuple(dict.fromkeys(numbers)), evidence=tuple(evidence),
                             review_reasons=tuple(reasons), status="NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED",
                             field_status={"purchase_time": "AUTO_ACCEPTED" if purchase and reliable(asdict(purchase)) and not ambiguous else "NEEDS_REVIEW",
                                           "payment_time": "AUTO_ACCEPTED" if payment and reliable(asdict(payment)) and not reasons else "NEEDS_REVIEW",
                                           "transaction_reference_time": "NEEDS_REVIEW" if reasons else "AUTO_ACCEPTED"})
