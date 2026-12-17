"""Measure parity per graph using deterministic FP32 tensors on each real provider."""
import argparse
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
import paddle.inference as paddle

from scripts.directml_devices import enumerate_devices

SHAPES = {"orientation": [(1,3,224,224)], "detection": [(1,3,128,192), (1,3,256,320)],
          "recognition": [(1,3,48,320), (1,3,48,640)]}


def paddle_predictor(folder):
    config = paddle.Config(str(folder / "inference.json"), str(folder / "inference.pdiparams"))
    config.disable_gpu()
    config.disable_glog_info()
    config.set_cpu_math_library_num_threads(4)
    return paddle.create_predictor(config)


def paddle_output(predictor, sample):
    names = predictor.get_input_names()
    if len(names) != 1:
        raise ValueError("The experiment expects a single image tensor")
    target = predictor.get_input_handle(names[0])
    target.reshape(sample.shape)
    target.copy_from_cpu(sample)
    predictor.run()
    return [predictor.get_output_handle(name).copy_to_cpu() for name in predictor.get_output_names()]


def ort_predictor(file, adapter=None):
    config = ort.SessionOptions()
    config.intra_op_num_threads = 4
    config.enable_mem_pattern = adapter is None
    config.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    providers = ["CPUExecutionProvider"]
    if adapter is not None:
        providers.insert(0, ("DmlExecutionProvider", {"device_id": adapter.index}))
    session = ort.InferenceSession(str(file), sess_options=config, providers=providers)
    if adapter is not None and "DmlExecutionProvider" not in session.get_providers():
        raise RuntimeError("DML provider unavailable")
    session.disable_fallback()
    return session


def parity(reference, result):
    if len(reference) != len(result):
        return {"same_output_count": False}
    output = []
    for before, after in zip(reference, result):
        if before.shape != after.shape:
            output.append({"shapes": [before.shape, after.shape]})
            continue
        difference = np.abs(before.astype("float64") - after.astype("float64"))
        output.append({"shape": list(before.shape), "fp32": before.dtype == after.dtype == np.float32,
                       "max_abs": float(difference.max()), "mean_abs": float(difference.mean()),
                       "equal_argmax_last_axis": bool(np.array_equal(before.argmax(-1), after.argmax(-1)))})
    return output


def run(source, converted, manifest):
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    devices = {}
    for item in enumerate_devices():
        if item.directx12:
            devices.setdefault((item.vendor, item.name, item.dedicated_bytes), item)
    rng = np.random.default_rng(29)
    records = {"available_providers": ort.get_available_providers(),
               "devices": {device.id: device.name for device in devices.values()}, "models": {}}
    for item in spec["models"]:
        role, name = item["role"], item["name"]
        raw = paddle_predictor(source / name)
        model = converted / name / "inference.onnx"
        samples = []
        for shape in SHAPES[role]:
            data = rng.uniform(-1, 1, size=shape).astype("float32")
            samples.append((data, paddle_output(raw, data)))
        results = {}
        for device in [None, *devices.values()]:
            key = device.id if device else "ORT CPU"
            try:
                session = ort_predictor(model, device)
                input_name, = [item.name for item in session.get_inputs()]
                results[key] = [{"input": list(data.shape), "outputs": parity(reference, session.run(None, {input_name: data}))}
                                for data, reference in samples]
                del session
            except Exception as exc:
                results[key] = {"error": str(exc)[:350]}
        records["models"][role] = results
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "converted", "manifest", "output"):
        parser.add_argument(name, type=Path)
    opt = parser.parse_args()
    measured = run(opt.source, opt.converted, opt.manifest)
    opt.output.write_text(json.dumps(measured, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({role: list(providers) for role, providers in measured["models"].items()}, ensure_ascii=True))
