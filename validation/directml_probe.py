"""Run a local OCR comparison without replacing the production engine."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import time

from order_date.ocr_engine import PaddleOCREngine
from scripts.directml_devices import enumerate_devices
from scripts.directml_engine import ONNXEngine

EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".pdf"}


def trace_sessions(sessions, events):
    """Trace only tensor shapes and duration, never inputs or model outputs."""
    def wrap(role, original):
        def measured(output_names, input_feed, *args, **kwargs):
            start = time.perf_counter()
            result = original(output_names, input_feed, *args, **kwargs)
            elapsed = time.perf_counter() - start
            events.append({"model": role, "seconds": elapsed,
                           "shapes": [list(value.shape) for value in input_feed.values()]})
            return result
        return measured

    for role, session in zip(("orientation", "detection", "recognition"), sessions, strict=True):
        session.run = wrap(role, session.run)


def warmup_orientation(sessions):
    """Probe the fixed FP32 classifier only. Do not use any document pixels."""
    import numpy as np

    classifier = sessions[0]
    image, = classifier.get_inputs()
    if image.type != "tensor(float)" or image.shape[1:] != [3, 224, 224]:
        raise ValueError("Expected the FP32 orientation classifier")
    start = time.perf_counter()
    classifier.run(None, {image.name: np.zeros((1, 3, 224, 224), dtype=np.float32)})
    return time.perf_counter() - start


def run(device, cases, source, converted, manifest, profile=False, repeats=1, trace=False,
        warm_orientation=False):
    started = time.perf_counter()
    if device == "paddle":
        os.environ["INVOICE_MODELS_DIR"] = str(source.resolve())
        engine = PaddleOCREngine(source, manifest, 4)
    elif device == "paddle-cuda":
        from order_date.ocr_runtime import GPUWorker
        engine = GPUWorker(source.resolve(), manifest.resolve(), 4, 4)
    else:
        selected = next((item for item in enumerate_devices() if item.id == device), None)
        if selected is None:
            raise ValueError("Unknown adapter identifier")
        engine = ONNXEngine(converted, manifest, selected, profile=profile)
    if device == "paddle":
        engine.pipeline
    elif device != "paddle-cuda":
        engine.create_session()
    cold = time.perf_counter() - started
    results = {"cold_seconds": cold, "files": {}, "warm": []}
    events = []
    try:
        if warm_orientation:
            results["orientation_warmup_seconds"] = warmup_orientation(engine.sessions)
            results["cold_seconds"] = time.perf_counter() - started
        if trace:
            trace_sessions(engine.sessions, events)
            results["trace"] = []
        def measure(path):
            events.clear()
            start = time.perf_counter()
            pages = engine.predict(path)
            seconds = time.perf_counter() - start
            if trace:
                results["trace"].append({"file": path.name, "calls": events.copy(),
                                         "outside_sessions": seconds - sum(e["seconds"] for e in events)})
            return pages, seconds

        for path in cases:
            pages, seconds = measure(path)
            results["files"][path.name] = {"seconds": seconds,
                                          "pages": [asdict(page) for page in pages]}
        for _ in range(repeats):
            elapsed = []
            for path in cases:
                pages, seconds = measure(path)
                elapsed.append({"file": path.name, "seconds": seconds, "pages": len(pages)})
            results["warm"].append(elapsed)
        if device == "paddle":
            results["runtime"] = {"device": "cpu", "engine": "paddle_static"}
        elif device == "paddle-cuda":
            results["runtime"] = engine.info
        else:
            results["runtime"] = engine.get_runtime_info()
    finally:
        if device == "paddle":
            engine.pipeline.close()
        elif device == "paddle-cuda":
            engine.close()
        else:
            engine.dispose()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices", action="store_true")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--converted", type=Path)
    parser.add_argument("--manifest", type=Path, default=Path("models/manifest.json"))
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--trace", action="store_true", help="Time ORT calls separately from host work")
    parser.add_argument("--warm-orientation", action="store_true", help="Include classifier warmup in cold time")
    args = parser.parse_args()
    if args.warm_orientation and args.device in {"paddle", "paddle-cuda", "cpu"}:
        parser.error("--warm-orientation requires a DirectML adapter")
    if args.trace and args.device in {"paddle", "paddle-cuda"}:
        parser.error("--trace requires an ONNX device")
    if args.devices:
        print(json.dumps([asdict(device) for device in enumerate_devices()], ensure_ascii=True))
        return
    if not (args.cases and args.output and (args.source if args.device in {"paddle", "paddle-cuda"} else args.converted)):
        parser.error("Supply cases, output, and the selected engine's model directory")
    if not 0 <= args.repeats <= 10:
        parser.error("Repeat count must be between 0 and 10")
    cases = sorted(p for p in args.cases.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS)
    if not cases:
        parser.error("No supported sample files")
    result = run(args.device, [path.resolve() for path in cases], args.source, args.converted,
                 args.manifest, args.profile, args.repeats, args.trace, args.warm_orientation)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"files":len(cases),"cold_seconds":result["cold_seconds"],"runtime":result["runtime"]}))


if __name__ == "__main__":
    main()
