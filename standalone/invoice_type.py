"""Invoice type detection shared by extraction and reporting."""

import re


def detect_invoice_type(pages):
    """Return the first matched type with page and evidence, or just value=None."""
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
