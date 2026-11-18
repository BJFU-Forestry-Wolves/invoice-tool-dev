from __future__ import annotations

from pathlib import Path
from dataclasses import asdict

from order_date.models import OCRPage, OCRTextBlock
from order_date.pdf_lock import PDF_LOCK
from .pdf_layout import LAYOUT_VERSION, make_blocks


def read_pdf_text(path: Path) -> tuple[OCRPage, ...]:
    if path.suffix.lower() != ".pdf" or not path.is_file():
        return ()
    try:
        import pypdfium2 as pdfium
        pages = []
        with PDF_LOCK, pdfium.PdfDocument(path) as document:
            for page_index in range(len(document)):
                page = document[page_index]
                origin_x, origin_y, right, top = page.get_bbox()
                width, height = right - origin_x, top - origin_y
                rotation = page.get_rotation()
                textpage = page.get_textpage()
                chars = []
                seen = {}
                duplicates = []
                try:
                    for index in range(textpage.count_chars()):
                        text = textpage.get_text_range(index, 1)
                        if not text.strip():
                            continue
                        left, bottom, right, top = textpage.get_charbox(index)
                        if right <= left or top <= bottom:
                            continue
                        # Some invoices draw identical glyphs repeatedly for faux-bold.
                        bucket = (text, int(left * 2), int(top * 2))
                        neighbors = [c for dx in (-1,0,1) for dy in (-1,0,1)
                                     for c in seen.get((text, bucket[1]+dx, bucket[2]+dy), [])]
                        duplicate = next((g for g in neighbors if abs(g["bbox"][0]-(left-origin_x)) <= .6 and
                                          abs(g["bbox"][1]-(height-(top-origin_y))) <= .6), None)
                        if duplicate:
                            duplicates.append(dict(index=index, same_as=duplicate["id"], text=text))
                            continue
                        try:
                            ll, lb, lr, lt = textpage.get_charbox(index, loose=True)
                            loose = [ll-origin_x, height-(lt-origin_y), lr-origin_x, height-(lb-origin_y)] if lr > ll and lt > lb else None
                        except (ValueError, RuntimeError):
                            loose = None
                        glyph = dict(id=f"P{page_index+1}-C{index}", index=index, text=text,
                                     bbox=[left-origin_x, height-(top-origin_y), right-origin_x, height-(bottom-origin_y)],
                                     loose_bbox=loose)
                        seen.setdefault(bucket, []).append(glyph)
                        chars.append(glyph)
                finally:
                    textpage.close()
                    page.close()
                blocks = make_blocks(chars, page_index)
                legacy = make_blocks(chars, page_index, legacy=True)
                pages.append(OCRPage(page_index, blocks, (width, height), "pdf_top_left", rotation,
                    dict(rule_version=LAYOUT_VERSION, legacy_blocks=[asdict(b) for b in legacy],
                         glyph_count=len(chars), suppressed_duplicates=duplicates)))
        return tuple(pages)
    except (ImportError, OSError, ValueError, RuntimeError):
        return ()
