"""Order anchors and conservative, review-only vertical card proposals."""
import re

from .extractor import bounds, relation
from .order_paid import normalize


def anchors(pages):
    found = []
    for page in pages:
        for label in page.blocks:
            text = normalize(label.normalized_text)
            matches = re.findall(r"订单(?:编号|号):?([0-9A-Za-z-]{8,})", text)
            value = label
            if re.fullmatch(r"订单(?:编号|号):?", text):
                nearby = [(relation(label, bounds(b)), b) for b in page.blocks if b is not label
                          and re.fullmatch(r"[0-9A-Za-z-]{8,}", normalize(b.normalized_text))]
                nearby = [(r, b) for r, b in nearby if r is not None]
                if nearby:
                    best = min(r for r, b in nearby)
                    tied = [b for r, b in nearby if r == best]
                    matches = [normalize(b.normalized_text) for b in tied]
                    if len(tied) == 1:
                        value = tied[0]
            if text.rstrip(":") == "订单信息":
                for candidate in page.blocks:
                    raw = normalize(candidate.normalized_text)
                    match = re.fullmatch(r"([0-9]{12,24})(复制)?", raw)
                    rel = relation(label, bounds(candidate))
                    if not match or not rel or rel[0] != 0:
                        continue
                    copied = match[2] or any(normalize(b.normalized_text) == "复制" and
                        (r := relation(candidate, bounds(b))) and r[0] == 0 and r[1] <= 2 for b in page.blocks)
                    if copied and not any(re.search("交易号|流水号|物流|快递|发票", b.normalized_text) and
                            (r := relation(b, bounds(candidate))) and r <= rel for b in page.blocks):
                        found.append(dict(number=match[1], page_index=page.page_index,
                                          bbox=list(bounds(candidate)), label_bbox=list(bounds(label))))
            for number in matches:
                found.append(dict(number=number, page_index=page.page_index,
                                  bbox=list(bounds(value)), label_bbox=list(bounds(label))))
    return found


def regions(pages, times, amounts):
    result = anchors(pages)
    for anchor in result:
        anchor.update(candidates=[], review_only=True)
    for page in pages:
        i = page.page_index
        group = sorted((a for a in result if a["page_index"] == i), key=lambda a: a["label_bbox"][1])
        if not group or any(a["label_bbox"][3] >= b["label_bbox"][1] for a, b in zip(group, group[1:])):
            continue
        items = [(c.time_type, c.value, c.bbox, c.label_bbox) for c in times if c.page_index == i]
        items += [("amount", c["value"], c["bbox"], c["label_bbox"])
                  for amount in amounts for c in amount["occurrences"] if c["page_index"] == i and c["match_method"] == "exact"]
        for field, value, box, label in items:
            if not box or not label:
                continue
            for j, a in enumerate(group):
                top = a["label_bbox"][3]
                bottom = group[j+1]["label_bbox"][1] if j+1 < len(group) else float("inf")
                if top <= min(box[1], label[1]) and max(box[3], label[3]) <= bottom:
                    a["candidates"].append(dict(field=field, value=value, bbox=list(box), label_bbox=list(label)))
    return result
