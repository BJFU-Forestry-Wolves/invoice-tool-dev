"""Experimental ORT pipeline. PaddleOCR supplies the unchanged page preprocessing and decoding."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from order_date.ocr_engine import PaddleOCREngine
from .directml_devices import CPU

DML = "DmlExecutionProvider"
ORT_CPU = "CPUExecutionProvider"
MODEL_ARGS = {"orientation": "doc_orientation_classify_model_dir",
              "detection": "text_detection_model_dir", "recognition": "text_recognition_model_dir"}


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class ONNXEngine:
    def __init__(self, converted, manifest, device=CPU, *, profile=False, threads=4):
        self.device = device
        self.converted = converted
        self.ort = None
        self.pipeline_instance = None
        self.sessions = []
        self.profile = profile
        self.profile_files = None
        self.threads = threads
        self.providers = []
        self.runtime_info = None
        spec = json.loads(manifest.read_text(encoding="utf-8"))
        receipt = json.loads((converted / "conversion.json").read_text(encoding="utf-8"))
        if receipt["source_manifest"] != digest(manifest):
            raise ValueError("Unexpected conversion source manifest")
        self.models = {}
        for entry in spec["models"]:
            role, name = entry["role"], entry["name"]
            model = converted / name
            record = receipt["models"][role]
            if (record["name"] != name or not record["converted"]
                    or record["sha256"] != digest(model / "inference.onnx")
                    or record["yaml_sha256"] != digest(model / "inference.yml")):
                raise ValueError(f"Unverified converted model: {role}")
            self.models[MODEL_ARGS[role]] = str(model)
        self.delegate = PaddleOCREngine(converted, manifest, threads, pipeline_factory=self._pipeline,
                                        device=device.id)

    def _pipeline(self):
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "1"
        os.environ["DISABLE_MODEL_SOURCE_CHECK"] = "True"
        import onnxruntime as ort
        from paddleocr import PaddleOCR

        self.ort = ort
        gpu = self.device.index is not None
        self.providers = [DML, ORT_CPU] if gpu else [ORT_CPU]
        if gpu and (not self.device.directx12 or DML not in ort.get_available_providers()):
            raise RuntimeError("Selected device has no available DirectML execution provider")
        options = {"providers": self.providers, "intra_op_num_threads": self.threads, "inter_op_num_threads": 1,
                   "execution_mode": "sequential", "enable_mem_pattern": not gpu}
        if gpu:
            options["provider_options"] = [{"device_id": self.device.index}, {}]
        pipeline_config = None
        if self.profile:
            from paddlex.inference.pipelines import load_pipeline_config

            self.profile_files = tempfile.TemporaryDirectory(prefix="invoice-ort-profile-")
            pipeline_config = load_pipeline_config("OCR")
            submodules = pipeline_config["SubModules"]
            preprocessing = pipeline_config["SubPipelines"]["DocPreprocessor"]["SubModules"]
            models = {"orientation": preprocessing["DocOrientationClassify"],
                      "detection": submodules["TextDetection"],
                      "recognition": submodules["TextRecognition"]}
            for role, config in models.items():
                config["engine_config"] = {"session_options": {"enable_profiling": True,
                                           "profile_file_prefix": str(Path(self.profile_files.name) / role)}}
        # Host preprocessing keeps the PaddleOCR device on CPU. The explicit
        # ONNX provider list selects the inference adapter independently.
        pipeline = PaddleOCR(**self.models, device="cpu", engine="onnxruntime", engine_config=options,
                             paddlex_config=pipeline_config,
                             use_doc_orientation_classify=True, use_doc_unwarping=False,
                             use_textline_orientation=False, cpu_threads=self.threads)
        self.pipeline_instance = pipeline
        px = pipeline.paddlex_pipeline
        if gpu:
            from .detector_batch import install_detector_batch
            install_detector_batch(px.text_det_model.pre_tfs)
        self.sessions = [predictor.runner.session for predictor in
                         (px.doc_preprocessor_pipeline.doc_ori_classify_model, px.text_det_model, px.text_rec_model)]
        for session in self.sessions:
            actual = session.get_providers()
            if self.providers[0] not in actual:
                raise RuntimeError(f"Requested provider unavailable in created session: {actual!r}")
            session.disable_fallback()
        return pipeline

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.dispose()

    def create_session(self):
        self.delegate.pipeline
        return self

    def predict(self, path, **kwargs):
        return self.delegate.predict(path, **kwargs)

    def self_test(self, path):
        pages = self.predict(path)
        if not pages or not any(p.blocks for p in pages):
            raise RuntimeError("Synthetic OCR did not return any text")
        return pages

    def benchmark(self, paths):
        measurements = []
        for path in paths:
            start = time.perf_counter()
            pages = self.predict(path)
            measurements.append({"case": path.name, "seconds": time.perf_counter() - start,
                                 "pages": len(pages),
                                 "text": [[block.text for block in page.blocks] for page in pages]})
        return measurements

    def get_runtime_info(self):
        if self.runtime_info is not None:
            return self.runtime_info
        info = {"device": self.device.id, "name": self.device.name,
                "requested_providers": self.providers,
                "enabled_providers": [session.get_providers() for session in self.sessions],
                "ort": self.ort.__version__ if self.ort else None}
        if self.profile:
            kernels = Counter()
            per_model = {}
            for role, session in zip(MODEL_ARGS, self.sessions, strict=True):
                model_kernels = Counter()
                profile = session.end_profiling()
                if profile:
                    for event in json.loads(Path(profile).read_text(encoding="utf-8")):
                        provider = event.get("args", {}).get("provider")
                        if event.get("cat") == "Node" and provider and event.get("name", "").endswith("_kernel_time"):
                            model_kernels[provider] += 1
                per_model[role] = dict(model_kernels)
                kernels.update(model_kernels)
            info["kernels"] = dict(kernels)
            info["model_kernels"] = per_model
            info["cpu_node_fallback"] = bool(self.device.index is not None and kernels[ORT_CPU])
        self.runtime_info = info
        return info

    def dispose(self):
        if self.pipeline_instance is not None:
            self.pipeline_instance.close()
            self.pipeline_instance = None
        self.delegate = None
        self.sessions.clear()
        if self.profile_files:
            self.profile_files.cleanup()
            self.profile_files = None
