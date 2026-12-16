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
    cudnn = metadata.version('nvidia-cudnn-cu12')
    if (Path(sys.executable).parent / 'python311._pth').exists() and cudnn != '9.9.0.52':
        raise RuntimeError('Managed GPU runtime requires the locked cuDNN 9.9 build')
    return dict(device="gpu:0", name=paddle.device.cuda.get_device_name(0),
                python=sys.version.split()[0], cuda=paddle.version.cuda(), cudnn=cudnn,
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
                    if command.get("checkpoints"):
                        def completed(page):
                            send(dict(id=request_id, kind="page", page=json.loads(_page_to_json(page))))
                        engine.predict(Path(command["path"]), start_page=command.get("start_page", 0), on_page=completed)
                        send(dict(id=request_id, kind="result", checkpointed=True))
                    else:
                        pages = engine.predict(Path(command["path"]))
                        send(dict(id=request_id, kind="result", pages=[json.loads(_page_to_json(p)) for p in pages]))
            else:
                raise ValueError("Unknown worker operation")
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            send(dict(id=request_id, kind="error", message=message,
                      gpu_fault=command.get("op") == "init" or is_gpu_fault(message),
                      oom=any(t in message.lower() for t in ("out of memory", "resourceexhausted"))))


def self_test(sample=None, models=None, manifest=None, *, device='gpu:0', benchmark=False):
    from PIL import Image, ImageDraw, ImageFont
    import tempfile
    from .model_manager import DEFAULT_MANIFEST, default_models_dir
    from .ocr_engine import PaddleOCREngine
    if models:
        os.environ['INVOICE_MODELS_DIR'] = str(models)
    started = time.monotonic()
    environment = gpu_check() if device == 'gpu:0' else {'device': 'cpu'}
    with tempfile.TemporaryDirectory(prefix="invoice_gpu_test_") as folder:
        path = Path(sample) if sample else Path(folder) / "selftest.png"
        if not sample:
            image = Image.new("RGB", (1000, 180), "white")
            fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            font_path = next((fonts / name for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc")
                              if (fonts / name).is_file()), None)
            if not font_path:
                raise RuntimeError("Windows Chinese self-test font unavailable")
            font = ImageFont.truetype(str(font_path), 60)
            ImageDraw.Draw(image).text((35, 45), "合成票据  实付金额 123.45", fill="black", font=font)
            image.save(path)
        engine = PaddleOCREngine(Path(models) if models else default_models_dir(),
                                 Path(manifest) if manifest else DEFAULT_MANIFEST, 4, device=device)
        engine.pipeline
        cold = time.monotonic() - started
        started = time.monotonic()
        pages = engine.predict(path)
        first = time.monotonic() - started
        text = " ".join(b.text for p in pages for b in p.blocks)
        if not text or (not sample and ("123.45" not in text or not any(c in text for c in "票据金额"))):
            raise RuntimeError("Actual GPU OCR sample failed")
        times, outputs = [], []
        if benchmark:
            import hashlib
            from PIL import Image
            base = Image.open(path).convert("RGB")
            order = Image.new("RGB", base.size, "white")
            tall = Image.new("RGB", (base.width, base.height * 4), "white")
            ImageDraw.Draw(order).text((35, 45), "合成订单  实付 123.45", fill="black", font=font)
            for index in range(4):
                tall.paste(base if index % 2 else order, (0, base.height * index))
            order_file, tall_file, pdf = (Path(folder) / filename for filename in ("order.png", "long.png", "two.pdf"))
            order.save(order_file)
            tall.save(tall_file)
            base.save(pdf, save_all=True, append_images=[order])
            for filename, case in ((path,"invoice"),(order_file,"order"),(tall_file,"long"),(pdf,"pdf")):
                for _ in range(2):
                    start = time.monotonic()
                    pages = engine.predict(filename)
                    elapsed = time.monotonic() - start
                    times.append(dict(case=case, pages=len(pages), seconds=elapsed))
                    content = "\n".join(" ".join(block.text.split()) for page in pages for block in page.blocks)
                    outputs.append(hashlib.sha256(content.encode("utf-8")).hexdigest())
        import psutil
        memory = psutil.Process().memory_info()
        return dict(self_test="passed", pages=len(pages), seconds=sum(item["seconds"] for item in times) if times else first,
                    cold=cold, first=first, times=times, outputs=outputs, environment=environment,
                    peakMemory=getattr(memory, "peak_wset", memory.rss))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--sample")
    parser.add_argument("--models")
    parser.add_argument("--manifest")
    parser.add_argument('--benchmark', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test(args.sample, args.models, args.manifest, benchmark=args.benchmark), ensure_ascii=True))
    else:
        serve()
