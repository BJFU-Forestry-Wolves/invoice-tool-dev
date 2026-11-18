"""Versioned, isolated GPU worker. stdout is exclusively JSON; native logs go to stderr."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

PROTOCOL = 1


def gpu_check():
    import importlib.metadata as metadata
    import paddle
    if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count() < 1:
        raise RuntimeError("Paddle CUDA runtime cannot access a GPU")
    paddle.set_device("gpu:0")
    value = paddle.matmul(paddle.ones([2, 2]), paddle.ones([2, 2]))
    if not value.place.is_gpu_place() or float(value.numpy()[0, 0]) != 2:
        raise RuntimeError("GPU arithmetic self-test failed")
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError("GPU worker requires Python 3.11")
    for package, expected in (("paddlepaddle-gpu", "3.2.0"), ("paddleocr", "3.7.0"), ("paddlex", "3.7.2")):
        if metadata.version(package) != expected:
            raise RuntimeError(f"GPU environment version mismatch: {package}, expected {expected}")
    return dict(device="gpu:0", name=paddle.device.cuda.get_device_name(0),
                python=sys.version.split()[0], cuda=paddle.version.cuda(), cudnn=metadata.version("nvidia-cudnn-cu12"),
                paddle=metadata.version("paddlepaddle-gpu"),
                paddleocr=metadata.version("paddleocr"), paddlex=metadata.version("paddlex"),
                precision="fp32", engine="paddle_static")


def is_gpu_fault(message):
    return any(word in message.lower() for word in
               ("cuda", "cudnn", "cublas", "out of memory", "resourceexhausted", "gpu", "device-side"))


def serve():
    # Save protocol FD before redirecting even C/C++ writes away from stdout.
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    def send(value):
        protocol.write(json.dumps(dict(version=PROTOCOL, **value), ensure_ascii=False) + "\n")
        protocol.flush()
    from .cache_db import _page_to_json
    from .ocr_engine import PaddleOCREngine
    from task_progress import TaskProgress, progress_context
    engine = None
    for line in sys.stdin:
        request_id = None
        command = {}
        try:
            command = json.loads(line)
            request_id = command["id"]
            if command.get("version") != PROTOCOL:
                raise RuntimeError("Unsupported OCR worker protocol")
            if command["op"] == "init":
                info = gpu_check()
                engine = PaddleOCREngine(Path(command["models"]), Path(command["manifest"]),
                                         command["threads"], device="gpu:0",
                                         recognition_batch_size=command["batch"])
                reporter = TaskProgress(lambda e: send(dict(id=request_id, kind="progress", event=e)))
                with progress_context(reporter):
                    engine.pipeline
                send(dict(id=request_id, kind="result", runtime=info))
            elif command["op"] == "predict":
                if engine is None:
                    raise RuntimeError("GPU worker is not initialized")
                reporter = TaskProgress(lambda e: send(dict(id=request_id, kind="progress", event=e)))
                with progress_context(reporter):
                    pages = engine.predict(Path(command["path"]))
                send(dict(id=request_id, kind="result", pages=[json.loads(_page_to_json(p)) for p in pages]))
            else:
                raise ValueError("Unknown worker operation")
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            send(dict(id=request_id, kind="error", message=message,
                      gpu_fault=command.get("op") == "init" or is_gpu_fault(message),
                      oom=any(t in message.lower() for t in ("out of memory", "resourceexhausted"))))


def self_test(sample=None):
    from PIL import Image, ImageDraw, ImageFont
    import tempfile
    from order_date_cli import MODEL_MANIFEST, default_models_dir
    from .ocr_engine import PaddleOCREngine
    print(json.dumps(gpu_check(), ensure_ascii=False))
    with tempfile.TemporaryDirectory(prefix="invoice_gpu_test_") as folder:
        path = Path(sample) if sample else Path(folder) / "selftest.png"
        if not sample:
            image = Image.new("RGB", (1000, 180), "white")
            font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf"
            font = ImageFont.truetype(str(font_path), 54)
            ImageDraw.Draw(image).text((35, 45), "PAYMENT 123.45", fill="black", font=font)
            image.save(path)
        started = time.monotonic()
        engine = PaddleOCREngine(default_models_dir(), MODEL_MANIFEST, 4, device="gpu:0")
        pages = engine.predict(path)
        text = " ".join(b.text for p in pages for b in p.blocks)
        if not text or (not sample and "123.45" not in text):
            raise RuntimeError("Actual GPU OCR sample failed")
        print(json.dumps(dict(self_test="passed", pages=len(pages), seconds=time.monotonic()-started), ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--sample")
    args = parser.parse_args()
    if args.self_test:
        self_test(args.sample)
    else:
        serve()
