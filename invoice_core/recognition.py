"""Facade exports for invoice recognition, classification, and OCR normalization."""

from order_date.ocr_normalizer import normalize_page
from payment_info.pdf_text import read_pdf_text
from standalone.invoice_type import detect_invoice_type
from standalone.extractor import classify_and_extract

__all__ = [
    "classify_and_extract",
    "detect_invoice_type",
    "normalize_page",
    "read_pdf_text",
]
