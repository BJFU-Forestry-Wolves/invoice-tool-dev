"""Compatibility API for the local invoice worker."""
from invoice_core.extraction import (
    FORM_FIELDS, REQUIRED, MAX_PAGES, clean, money, valid_day, validate,
    problems, renderer, value_from_words, party, details, field_evidence,
)
from invoice_core.rapid import model, rasterize
from invoice_core.engines import RapidOCRAdapter
from invoice_core.contracts import RecognitionRequest
from invoice_core.tasks import TaskContext
from pathlib import Path


def read_invoice(path, digest, progress=lambda *_: None, force_ocr=False):
    context = TaskContext(lambda event: progress(event.stage, event.current, event.total))
    result = RapidOCRAdapter().recognize(RecognitionRequest(Path(path), digest, force_ocr), context)
    return {key: getattr(result, key) for key in ("fields", "candidates", "raw", "issues", "method", "pages")}
