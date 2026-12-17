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


def run(device, cases, source, converted, manifest, profile=False, repeats=1):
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
    try:
        for path in cases:
            start = time.perf_counter()
            pages = engine.predict(path)
            results["files"][path.name] = {"seconds": time.perf_counter()-start,
                                          "pages": [asdict(page) for page in pages]}
        for _ in range(repeats):
            elapsed = []
            for path in cases:
                start = time.perf_counter()
                pages = engine.predict(path)
                elapsed.append({"file": path.name, "seconds": time.perf_counter()-start, "pages": len(pages)})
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
    args = parser.parse_args()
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
                 args.manifest, args.profile, args.repeats)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"files":len(cases),"cold_seconds":result["cold_seconds"],"runtime":result["runtime"]}))


if __name__ == "__main__":
    main()
