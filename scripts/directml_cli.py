"""Local Windows OCR prototype with ONNX CPU and DirectML providers."""
import argparse
from contextlib import ExitStack
from dataclasses import asdict
import json
from pathlib import Path
from statistics import median
import sys

from scripts.directml_devices import CPU, automatic_devices, enumerate_devices
from scripts.directml_engine import ONNXEngine


def select_device(devices, factory, sample):
    timings, diagnostics = {}, {}
    with factory(CPU) as engine:
        expected = [[block.text for block in page.blocks] for page in engine.self_test(sample)]
        timings[CPU] = median(item["seconds"] for item in engine.benchmark([sample] * 3))
    # Test larger adapters first. DXGI may expose logical views of one GPU.
    hardware = automatic_devices(devices)
    tested = set()
    for device in hardware:
        signature = device.id
        if signature in tested:
            continue
        tested.add(signature)
        try:
            with factory(device) as engine:
                actual = [[block.text for block in page.blocks] for page in engine.self_test(sample)]
                if actual != expected:
                    diagnostics[device.id] = "The calibration text differs from ONNX CPU"
                    continue
                times = engine.benchmark([sample] * 3)
                if any(item["text"] != expected for item in times):
                    diagnostics[device.id] = "The calibration text changed between runs"
                    continue
                timings[device] = median(item["seconds"] for item in times)
        except Exception as error:
            diagnostics[device.id] = type(error).__name__
    return min(timings, key=timings.get), {device.id: elapsed for device, elapsed in timings.items()}, diagnostics


def predict_document(engine, path, completed):
    """Checkpoint each delivered PDF page, including pages preceding a provider error."""
    if path.suffix.lower() != ".pdf":
        return engine.predict(path)
    offset = len(completed)

    def checkpoint(page):
        if page.page_index != len(completed):
            raise ValueError("Non-contiguous PDF page sequence")
        completed.append(page)

    pages = engine.predict(path, start_page=offset, on_page=checkpoint)
    if len(pages) != len(completed) - offset:
        raise ValueError("Incomplete PDF page callbacks")
    return tuple(completed)


def package_root():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()


def main():
    root = package_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices", action="store_true")
    parser.add_argument("--device", default="cpu", help="cpu, auto, or an identifier from --devices")
    parser.add_argument("--calibration", type=Path, default=root / "calibration.jpg")
    parser.add_argument("--models", type=Path, default=root / "ocr-models")
    parser.add_argument("--manifest", type=Path, default=root / "models/manifest.json")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("documents", type=Path, nargs="*")
    args = parser.parse_args()
    devices = enumerate_devices()
    if args.devices:
        print(json.dumps([asdict(device) for device in devices], ensure_ascii=True))
        return
    if not args.documents or not args.output:
        parser.error("Specify document paths and a new output JSON file")
    if any(not document.is_file() for document in args.documents):
        parser.error("Every input document must be an existing file")
    if args.output.exists():
        parser.error("Choose a new output path")
    if args.device == "auto" and not args.calibration.is_file():
        parser.error("Automatic benchmarking requires a synthetic --calibration image")

    def factory(device, profile=False):
        return ONNXEngine(args.models, args.manifest, device, profile=profile)

    if args.device == "auto":
        device, timings, diagnostics = select_device(devices, factory, args.calibration.resolve())
    else:
        device = next((item for item in devices if item.id == args.device), None)
        if device is None:
            parser.error("Choose a device listed by --devices")
        timings, diagnostics = {}, {}
    results = {"calibration_seconds": timings, "diagnostics": diagnostics, "documents": []}
    with ExitStack() as stack:
        engine = stack.enter_context(factory(device, args.profile))
        for document in args.documents:
            completed = []
            initial_device = device.id
            retained = 0
            try:
                pages = predict_document(engine, document.resolve(), completed)
            except Exception as error:
                if args.device != "auto" or device == CPU:
                    raise
                diagnostics[device.id] = f"Execution failed: {type(error).__name__}"
                stack.close()
                device = CPU
                engine = stack.enter_context(factory(device, args.profile))
                retained = len(completed)
                pages = predict_document(engine, document.resolve(), completed)
            if not pages:
                raise ValueError(f"No pages found in {document.name}")
            results["documents"].append({"name": document.name, "device": device.id,
                                         "page_devices": [initial_device] * retained + [device.id] * (len(pages) - retained),
                                         "pages": [asdict(page) for page in pages]})
        results["runtime"] = engine.get_runtime_info()
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
