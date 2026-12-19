"""Runtime discovery. Loading this module does not start inference."""
from importlib.util import find_spec
import os
from pathlib import Path
import sys

from .contracts import EngineCapabilities
from .errors import CoreError
from .engines import PageEngine, RapidOCRAdapter


def model_root(models=None):
    return Path(models or os.getenv("INVOICE_MODELS_DIR") or "models").resolve()


def capabilities(models=None):
    root = model_root(models)
    available = (root / "conversion.json").is_file() and all(
        find_spec(m) for m in ("onnxruntime", "paddleocr"))
    ids = ["cpu"]
    if available and sys.platform == "win32":
        from order_date.onnx_runtime import devices
        ids = [d.id for d in devices()]
    legacy = bool(find_spec("paddle") and find_spec("paddleocr") and
                  any(root.glob("*/inference.pdiparams")))
    return [RapidOCRAdapter().capabilities(),
            EngineCapabilities("onnx", available, tuple(ids),
                               "" if available else "onnxruntime, paddleocr, converted models"),
            EngineCapabilities("legacy", legacy, ("cpu",),
                               "" if legacy else "paddle, paddleocr, local Paddle models"),
            EngineCapabilities("fixture", True, ("cpu",))]


class FixtureOCRAdapter(PageEngine):
    """Explicit synthetic input only. Never selected automatically."""
    id = "fixture"

    def capabilities(self):
        return EngineCapabilities(self.id, True, ("cpu",))

    def begin(self, request):
        import json
        self.pages = json.loads(request.path.with_suffix(".json").read_text("utf-8"))["pages"]

    def read_page(self, ref, index):
        from order_date.models import OCRPage, OCRTextBlock
        lines = self.pages[index]
        blocks = tuple(OCRTextBlock(line, line, 1., ((0,y),(500,y),(500,y+18),(0,y+18)), index)
                       for i, line in enumerate(lines) for y in [20*i])
        return OCRPage(index, blocks, (500, max(20,len(lines)*20)), "image_top_left"), len(self.pages)


class BatchAdapter(PageEngine):
    def __init__(self, models, device):
        self.root = model_root(models)
        self.device = device
        self.runtime = None

    @property
    def fingerprint(self):
        from .files import sha256_path
        receipt = self.root / "conversion.json"
        return (str(self.root), sha256_path(receipt) if receipt.is_file() else None)

    def capabilities(self):
        return next(c for c in capabilities(self.root) if c.id == self.id)

    def begin(self, request):
        self.path = request.path
        self.pages = None
        self.actual_device = "cpu"
        self.fallback_reason = ""

    def read_page(self, ref, index):
        if self.pages is None:
            if self.runtime is None:
                self.runtime = self.open()
            self.pages = self.runtime.predict(self.path)
            if hasattr(self.runtime, "selected"):
                self.actual_device = self.runtime.selected.id
                if self.device not in ("auto", self.actual_device):
                    self.fallback_reason = "DEVICE_FALLBACK"
        return self.pages[index], len(self.pages)

    def close(self):
        if self.runtime is not None and hasattr(self.runtime, "close"):
            self.runtime.close()
        self.runtime = None
        self.pages = None


class OnnxAdapter(BatchAdapter):
    id = "onnx"

    def open(self):
        from order_date.model_manager import DEFAULT_MANIFEST
        if self.device == "cpu" or sys.platform != "win32":
            from scripts.directml_engine import ONNXEngine
            return ONNXEngine(self.root, DEFAULT_MANIFEST)
        from order_date.onnx_runtime import DeviceEngine
        return DeviceEngine(self.root, DEFAULT_MANIFEST, 4, self.device)

    def close(self):
        if hasattr(self.runtime, "dispose"):
            self.runtime.dispose()
        super().close()


class LegacyOCRAdapter(BatchAdapter):
    id = "legacy"

    def open(self):
        from order_date.model_manager import DEFAULT_MANIFEST
        from order_date.ocr_engine import PaddleOCREngine, validate_models
        validate_models(self.root, DEFAULT_MANIFEST)
        if model_root() != self.root or not os.getenv("INVOICE_MODELS_DIR"):
            raise CoreError("ENGINE_UNAVAILABLE", "Set INVOICE_MODELS_DIR to verified Paddle models")
        return PaddleOCREngine(self.root, DEFAULT_MANIFEST, 4)


def create_engine(name, models=None, device="auto"):
    constructors = {"rapid": RapidOCRAdapter, "fixture": FixtureOCRAdapter,
                    "onnx": lambda: OnnxAdapter(models, device),
                    "legacy": lambda: LegacyOCRAdapter(models, device)}
    if name not in constructors:
        raise CoreError("ENGINE_UNAVAILABLE", "Unknown OCR engine")
    engine = constructors[name]()
    cap = engine.capabilities()
    if not cap.available or device not in ("auto", *cap.devices):
        raise CoreError("ENGINE_UNAVAILABLE", cap.reason or "Unsupported device")
    return engine
