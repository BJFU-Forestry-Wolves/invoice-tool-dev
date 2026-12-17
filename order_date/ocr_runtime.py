"""Choose the desktop runtime before importing any legacy implementation."""
import os
import sys

if os.environ.get("INVOICE_OCR_BACKEND") == "onnx" or getattr(sys, "frozen", False) and os.environ.get("INVOICE_MODE") == "desktop":
    from . import onnx_runtime as runtime
else:
    from . import legacy_runtime as runtime

sys.modules[__name__] = runtime
