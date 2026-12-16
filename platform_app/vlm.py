"""Read-only order evidence for optional desktop visual review."""
import re

from standalone.review import validate_edits
from standalone.source_preview import ProblemAnchor, project_box


FIELDS = ("number", "amount", "purchase", "payment")
NUMBER = re.compile(r"[0-9A-Za-z-]{8,64}")


def _candidate(field, raw, page, size):
    value = raw.get("value")
    if not isinstance(value, str) or raw.get("match_method") != "exact" or not raw.get("bbox"):
        return None
    if field == "amount":
        if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
            return None
        if any("歧义" in reason or "位置" in reason for reason in raw.get("review_reasons", ())):
            return None
        value = validate_edits({"order_paid_amount": value})["order_paid_amount"]
    else:
        if raw.get("corrected"):
            return None
        try:
            value = validate_edits({"payment_time": value})["payment_time"]
        except ValueError:
            return None
    text = raw.get("evidence")
    if not value or not isinstance(text, str) or not text.strip():
        return None
    point = ProblemAnchor("", "", page, raw["bbox"], raw.get("coordinate_space"),
                          raw.get("page_size"), raw.get("rotation"))
    location = project_box(point, *size)
    bbox = [round(value / size[index % 2], 5) for index, value in enumerate(location)] if location else None
    return dict(value=value, evidence=text[:240], page=page, bbox=bbox)


def order_evidence(document, page, size):
    """Use exact OCR and existing order regions. Document-level overrides cannot vouch for a model."""
    detected = document.detected
    regions = detected.get("order_regions") or []
    page_regions = [region for region in regions if region.get("page_index") == page]
    doc_numbers = set(detected.get("order_numbers") or ())
    doc_numbers.update(region.get("number") for region in regions)
    doc_numbers.discard(None)

    fallback_kind = "order" if document.effective_kind == "order" or page_regions else ""
    if document.page_types.get(str(page + 1), fallback_kind) not in ("order", "mixed"):
        return []
    if len(page_regions) > 20 or (not page_regions and doc_numbers):
        return []
    if len({region.get("number") for region in page_regions}) != len(page_regions):
        return []

    options = {
        "amount": [row for group in detected.get("order_paid_candidates", ())
                   for row in group.get("occurrences", ()) if row.get("page_index") == page],
        **{kind: [row for row in detected.get("time_candidates", ())
                  if row.get("page_index") == page and row.get("time_type") == kind]
           for kind in ("purchase", "payment")},
    }

    groups = []
    for region in page_regions or [None]:
        number = region.get("number") if region else None
        if region and (not isinstance(number, str) or not NUMBER.fullmatch(number) or not any(ch.isdigit() for ch in number)):
            continue
        group = {key: [] for key in FIELDS}
        if number:
            group["number"] = [dict(value=number, evidence=number, page=page, bbox=None)]
        for field, rows in options.items():
            for row in rows:
                if region and (len(page_regions) > 1 or len(doc_numbers) > 1) and not any(
                    entry.get("field") == field and entry.get("bbox") == row.get("bbox")
                    and entry.get("label_bbox") == row.get("label_bbox") and entry.get("value") == row.get("value")
                    for entry in region.get("candidates", ())
                ):
                    continue
                if checked := _candidate(field, row, page, size):
                    group[field].append(checked)
            if len(group[field]) > 20:
                group[field] = []
        if any(group.values()):
            groups.append(group)
    return groups
