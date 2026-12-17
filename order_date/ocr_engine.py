from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import threading
from time import monotonic
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .models import OCRPage
from .ocr_normalizer import normalize_page


OCR_ADAPTER_VERSION = "2"


class OCRModelError(RuntimeError):
    pass


def _version(package: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def engine_fingerprint(manifest_path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(manifest_path.read_bytes())
    if os.environ.get("INVOICE_OCR_BACKEND") == "onnx":
        digest.update((manifest_path.parent / "onnx-receipt.txt").read_bytes())
        digest.update(_version("onnxruntime-directml").encode())
    digest.update(f"\0ocr_adapter={OCR_ADAPTER_VERSION}".encode())
    for package in ("paddleocr", "paddlepaddle", "paddlex"):
        digest.update(f"\0{package}={_version(package)}".encode())
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_models(models_dir: Path, manifest_path: Path) -> None:
    if os.environ.get("INVOICE_OCR_BACKEND") == "onnx":
        from scripts.directml_engine import ONNXEngine
        if _sha256(models_dir / "conversion.json") != (manifest_path.parent / "onnx-receipt.txt").read_text().strip():
            raise OCRModelError("ONNX 模型清单校验失败")
        ONNXEngine(models_dir, manifest_path).dispose()
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for model in manifest["models"]:
        direct_model_dir = models_dir / model["name"]
        official_model_dir = models_dir / "official_models" / model["name"]
        model_dir = direct_model_dir if direct_model_dir.is_dir() else official_model_dir
        checks = (
            (model_dir / "inference.json", model["inference_json_sha256"]),
            (model_dir / "inference.pdiparams", model["parameters_sha256"]),
        )
        for path, expected in checks:
            if not path.is_file():
                raise OCRModelError(f"模型文件缺失: {model['name']}/{path.name}")
            if _sha256(path) != expected:
                raise OCRModelError(f"模型文件哈希不匹配: {model['name']}/{path.name}")


def _payload(item: Any) -> dict[str, Any]:
    if hasattr(item, "json"):
        value = item.json() if callable(item.json) else item.json
    elif hasattr(item, "to_dict"):
        value = item.to_dict()
    else:
        value = item
    if not isinstance(value, dict):
        raise ValueError(f"不支持的 PaddleOCR 结果类型: {type(value).__name__}")
    if set(value) == {"res"} and isinstance(value["res"], dict):
        value = value["res"]
    return value


class PaddleOCREngine:
    _shared: "PaddleOCREngine | None" = None
    _shared_key: tuple[str, str, int] | None = None
    _lock = threading.Lock()

    def __init__(
        self,
        models_dir: Path,
        manifest_path: Path,
        cpu_threads: int,
        pipeline_factory: Callable[[], Any] | None = None,
        device: str = "cpu",
        recognition_batch_size: int = 4,
    ):
        self.models_dir = models_dir.resolve()
        self.manifest_path = manifest_path.resolve()
        self.cpu_threads = cpu_threads
        self.device = device
        self.recognition_batch_size = recognition_batch_size
        self.fingerprint = engine_fingerprint(self.manifest_path)
        self._pipeline_factory = pipeline_factory
        self._pipeline: Any | None = None

    @classmethod
    def get_shared(cls, models_dir: Path, manifest_path: Path, cpu_threads: int) -> "PaddleOCREngine":
        key = (str(models_dir.resolve()), str(manifest_path.resolve()), cpu_threads)
        with cls._lock:
            if cls._shared is None:
                cls._shared = cls(models_dir, manifest_path, cpu_threads)
                cls._shared_key = key
            elif cls._shared_key != key:
                raise RuntimeError("PaddleOCR 单例已使用不同配置初始化")
            return cls._shared

    def _create_pipeline(self):
        from task_progress import emit_progress
        started = monotonic()
        emit_progress("model_init",0,0,"正在初始化本地OCR模型")
        validate_models(self.models_dir, self.manifest_path)
        os.environ["PADDLE_PDX_CACHE_HOME"] = str(self.models_dir)
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "1"
        from paddleocr import PaddleOCR

        parameters = {"lang": "ch", "ocr_version": "PP-OCRv6"}
        if os.environ.get("INVOICE_MODELS_DIR"):
            # The migration runtime uses explicitly verified local weights. A cache
            # home alone can make PaddleX download a second, unverified copy.
            parameters = {}
            roles = {"orientation": "doc_orientation_classify_model_dir",
                     "detection": "text_detection_model_dir", "recognition": "text_recognition_model_dir"}
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            for model in manifest["models"]:
                directory = self.models_dir / model["name"]
                if not directory.is_dir(): directory = self.models_dir / "official_models" / model["name"]
                parameters[roles[model["role"]]] = str(directory)
        pipeline = PaddleOCR(
            **parameters,
            device=self.device,
            engine="paddle_static",
            **({"precision": "fp32", "enable_hpi": False} if self.device != "cpu" else {}),
            # Avoid unsupported oneDNN fusion paths on the Windows CPU runtime.
            # This selects ordinary CPU kernels; model files and cached OCR stay.
            enable_mkldnn=False,
            use_doc_orientation_classify=True,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            cpu_threads=self.cpu_threads,
            **({"text_recognition_batch_size": self.recognition_batch_size} if self.device != "cpu" else {}),
        )
        emit_progress("model_init",1,1,"OCR模型已就绪", initialization_seconds=monotonic()-started)
        return pipeline

    @property
    def pipeline(self):
        if self._pipeline is None:
            self._pipeline = self._pipeline_factory() if self._pipeline_factory else self._create_pipeline()
        return self._pipeline

    def predict(self, path: Path, *, start_page=0, on_page=None) -> tuple[OCRPage, ...]:
        if not start_page:
            return self._predict(path, 0, on_page)
        if path.suffix.lower() != ".pdf":
            # Supported image formats yield one page in the Paddle pipeline.
            return ()
        import tempfile
        import pypdfium2 as pdfium
        from .pdf_lock import PDF_LOCK
        with tempfile.TemporaryDirectory(prefix="invoice-ocr-retry-") as folder:
            remainder = Path(folder) / "remaining.pdf"
            with PDF_LOCK, pdfium.PdfDocument(path) as source:
                if start_page >= len(source):
                    return ()
                with pdfium.PdfDocument.new() as subset:
                    subset.import_pages(source, list(range(start_page, len(source))))
                    subset.save(remainder)
            return self._predict(remainder, start_page, on_page)

    def _predict(self, path, start_page, on_page):
        from task_progress import emit_progress
        started = monotonic()
        pipeline = self.pipeline
        # predict_iter is lazy: the first native inference happens on iteration.
        # Announce it before entering native code, rather than leaving model_init
        # visible until a complete page has been recognised.
        emit_progress("ocr_inference", 0, 0, actual_device=self.device)
        results: Iterable[Any] = pipeline.predict_iter(str(path))
        pages = []
        page_started = monotonic()
        for page_index, item in enumerate(results, start_page):
            emit_progress("ocr_page", page_index + 1, 0, path.name,
                          actual_device=self.device, page=page_index + 1,
                          page_seconds=monotonic()-page_started)
            page_started = monotonic()
            payload = _payload(item)
            if start_page:
                payload = {**payload, 'page_index': page_index}
            blocks = normalize_page(payload, default_page_index=page_index)
            # The live result retains the actual corrected raster; JSON exports
            # intentionally omit it. Never infer the frame from recognized text.
            raw_preprocess = item.get("doc_preprocessor_res", {}) if hasattr(item, "get") else {}
            preprocess = payload.get("doc_preprocessor_res") or {}
            angle = raw_preprocess.get("angle", preprocess.get("angle"))
            raster = raw_preprocess.get("output_img")
            shape = getattr(raster, "shape", None)
            if shape is None and angle == 0:
                shape = payload.get("input_img_shape")
            size = (float(shape[1]), float(shape[0])) if shape is not None and len(shape) >= 2 and angle in (0, 90, 180, 270) else None
            pages.append(OCRPage(page_index=page_index, blocks=blocks, page_size=size,
                                 coordinate_space="ocr_top_left" if size else None,
                                 rotation=int(angle) if size else None))
            if on_page:
                on_page(pages[-1])
        emit_progress("ocr_file", 1, 1, path.name, actual_device=self.device,
                      inference_seconds=monotonic()-started, pages=len(pages))
        return tuple(pages)
