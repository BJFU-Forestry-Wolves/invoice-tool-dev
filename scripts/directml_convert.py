"""Convert the exact, verified PP-OCRv6 Paddle artifacts in an isolated environment."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import onnx


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def convert(source, manifest, output, opset=17, converter=None):
    source = source.resolve(strict=True)
    output = output.resolve()
    if output.is_relative_to(source):
        raise ValueError("Output cannot be inside the original models")
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    tool = converter.resolve(strict=True) if converter else Path(sys.executable)
    if not tool.is_file():
        raise RuntimeError("Provide the Python interpreter with Paddle2ONNX installed")
    converter_info = subprocess.check_output(
        [str(tool), "-B", "-c",
         "import importlib.metadata as m,json; print(json.dumps({p:m.version(p) for p in "
         "['paddlepaddle','paddle2onnx','onnx','polygraphy','onnx-graphsurgeon']}))"],
        timeout=20, text=True)
    for entry in spec["models"]:
        model = source / entry["name"]
        for file, field in (("inference.json", "inference_json_sha256"),
                            ("inference.pdiparams", "parameters_sha256")):
            if digest(model / file) != entry[field]:
                raise ValueError(f"Input hash does not match the manifest for {entry['role']}/{file}")
    output.mkdir(parents=True, exist_ok=False)
    results = {"source_manifest": digest(manifest), "opset": opset,
               "converter_dependencies": json.loads(converter_info), "models": {}}
    errors = False
    for entry in spec["models"]:
        model = source / entry["name"]
        target = output / entry["name"]
        target.mkdir()
        graph = target / "inference.onnx"
        # The upstream PIR decomposer can write next to its input graph.
        # Give it private copies so the validated source models remain untouched.
        with tempfile.TemporaryDirectory(prefix="input-", dir=target) as scratch:
            for file in ("inference.json", "inference.pdiparams"):
                shutil.copyfile(model / file, Path(scratch) / file)
            process = subprocess.run(
                [str(tool), "-B", "-c", "from paddle2onnx.command import main; main()", "--model_dir", scratch, "--model_filename", "inference.json",
                 "--params_filename", "inference.pdiparams", "--save_file", str(graph),
                 "--opset_version", str(opset), "--enable_onnx_checker", "True"],
                cwd=output, capture_output=True, timeout=420, check=False)
        (target / "convert.log").write_bytes(process.stdout + process.stderr)
        if process.returncode or not graph.is_file():
            results["models"][entry["role"]] = {"converted": False, "exit": process.returncode}
            errors = True
            print(entry["role"], "conversion failed", process.returncode, flush=True)
            continue
        model_graph = onnx.load(graph, load_external_data=False)
        attributes = (onnx.TensorProto.FLOAT16, onnx.TensorProto.BFLOAT16)
        if any(tensor.data_type in attributes or tensor.external_data for tensor in model_graph.graph.initializer):
            raise ValueError("The prototype requires embedded FP32 weights")
        onnx.checker.check_model(str(graph))
        shutil.copyfile(model / "inference.yml", target / "inference.yml")
        record = {"converted": True, "name": entry["name"], "sha256": digest(graph),
                  "yaml_sha256": digest(target / "inference.yml"), "bytes": graph.stat().st_size,
                  "operators": sorted({node.op_type for node in model_graph.graph.node}),
                  "inputs": {item.name: onnx.helper.printable_type(item.type)
                             for item in model_graph.graph.input},
                  "outputs": {item.name: onnx.helper.printable_type(item.type)
                              for item in model_graph.graph.output}}
        results["models"][entry["role"]] = record
        print(entry["role"], record["bytes"], record["inputs"], flush=True)
    (output / "conversion.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("source", type=Path)
    args.add_argument("manifest", type=Path)
    args.add_argument("output", type=Path)
    args.add_argument("--opset", type=int, default=17)
    args.add_argument("--converter", type=Path, help="Path to the Python interpreter in the converter environment")
    options = args.parse_args()
    convert(options.source, options.manifest, options.output, options.opset, options.converter)
