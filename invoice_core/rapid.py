"""RapidOCR page adapter. Native dependencies load on first image only."""
import os
import re
from dataclasses import replace
from functools import lru_cache

from .extraction import clean, renderer, MAX_PAGES
from .models import OCRPage
from .recognition import normalize_page


@lru_cache(maxsize=1)
def model():
    import cv2

    cv2.setNumThreads(1)
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(
        intra_op_num_threads=min(4, os.cpu_count() or 1),
        inter_op_num_threads=1,
        det_limit_side_len=1248,
        det_limit_type="max",
        max_side_len=2200,
        text_score=0.45,
    )


def rasterize(ref, index):
    image, count = renderer.render(ref, index, edge=1900)
    if count > MAX_PAGES:
        raise ValueError(f"超过 {MAX_PAGES} 页，请拆分文件后再识别")
    import numpy as np

    result, _ = model()(np.asarray(image)[:, :, ::-1].copy())
    result = result or []
    blocks = normalize_page(
        {
            "rec_texts": [x[1] for x in result],
            "rec_scores": [x[2] for x in result],
            "rec_polys": [x[0] for x in result],
        },
        index,
    )

    # A detector can merge the adjacent product and specification columns. Only
    # rerun the small product crop when the box crosses the header midpoint.
    def center(b):
        return sum(x for x, y in b.polygon) / len(b.polygon)

    item = next((b for b in blocks if clean(b.text) == "项目名称"), None)
    spec = next((b for b in blocks if clean(b.text) == "规格型号"), None)
    if item and spec and center(item) < center(spec):
        split = int((center(item) + center(spec)) / 2)
        line_height = max(y for x, y in item.polygon) - min(y for x, y in item.polygon)
        cutoff = max(y for x, y in item.polygon)
        updated = []
        for b in blocks:
            x1, y1 = map(min, zip(*b.polygon))
            x2, y2 = map(max, zip(*b.polygon))
            if (
                "*" in b.text
                and x1 < center(item)
                and x2 > split + line_height
                and y1 >= cutoff - line_height * 0.5
                and len(updated) < 90
            ):
                # Project the end of the centered item label onto the page grid.
                right = int(min(x2, split + line_height * 1.05))
                crop = image.crop((max(0, int(x1) - 5), max(0, int(y1) - 1), right, int(y2) + 2))
                rec, _ = model()(
                    np.asarray(crop)[:, :, ::-1].copy(), use_det=False, use_cls=False, use_rec=True
                )
                if rec and len(rec[0]) == 2:
                    text, confidence = rec[0]
                    part = clean(text)
                    before = clean(b.text)
                    if (
                        confidence > 0.8
                        and before.startswith(part)
                        and part.count("*") >= 2
                        and part.rsplit("*", 1)[1]
                        and len(before) > len(part)
                    ):
                        b = replace(
                            b, text=text, normalized_text=text, confidence=min(confidence, b.confidence)
                        )
            updated.append(b)
        blocks = tuple(updated)
    # Seals often split the title. Re-read the header band on landscape invoices.
    if image.width > image.height and any("发票" in b.text for b in blocks):
        w, h = image.size
        rect = (int(0.30 * w), int(0.047 * h), int(0.68 * w), int(0.119 * h))
        band = np.asarray(image.crop(rect))[:, :, ::-1].copy()
        title, _ = model()(band, use_det=False, use_cls=False, use_rec=True)
        if (
            title
            and title[0][1] > 0.82
            and re.fullmatch(r"电子发票[(]?(?:增值税)?(?:普通|专用)发票[)]?", clean(title[0][0]))
        ):
            x, y, u, v = rect
            extra = normalize_page(
                {
                    "rec_texts": [title[0][0]],
                    "rec_scores": [title[0][1]],
                    "rec_polys": [[[x, y], [u, y], [u, v], [x, v]]],
                },
                index,
            )
            blocks = extra + blocks
    return OCRPage(index, blocks, image.size, "image_top_left"), count
