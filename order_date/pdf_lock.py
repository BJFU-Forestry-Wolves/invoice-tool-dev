"""PDFium is process-global and must not be called concurrently by previews."""
from threading import RLock

PDF_LOCK = RLock()
