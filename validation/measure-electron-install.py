"""Measure isolated Setup installs and a real, separately verified repair-media cleanup."""
import argparse
import base64
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

# Keep synthetic installation fixtures apart from an installed workbench.
repository = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repository))
from platform_app.gpu_archive import reclaim_bundle

spec = importlib.util.spec_from_file_location("measure_size", repository / "scripts/audit_electron_size.py")
sizes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sizes)


def setup(folder, variant, root):
    executable, = folder.glob(f"*-{variant}-windows-x64-SetupTest.exe")
    result = subprocess.run([str(executable.resolve()), "--test", str(root)], capture_output=True, timeout=300)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace"))
    return root / "Programs" / "InvoicePlatformWorkbench"


def size(*paths):
    summary = sizes.inspect_trees(paths, check_duplicates=False)
    return {key: summary[key] for key in ("bytes", "deduplicated_bytes", "allocated_bytes", "file_id_count")}


def measure(folders, runtime):
    records = {}
    for tag, folder in folders.items():
        with tempfile.TemporaryDirectory(prefix="invoice-setup-test-") as temporary:
            root = Path(temporary).resolve()
            assert root.parent == Path(tempfile.gettempdir()).resolve()
            program = setup(folder, "standard", root)
            record = {"standard": size(program), "standard_plus_gpu": size(program, runtime)}
            program = setup(folder, "offline", root)
            record.update(offline=size(program), offline_plus_gpu=size(program, runtime))
            if tag == "candidate":
                parts = program / "resources" / "offline-gpu"
                envelope = json.loads((parts / "gpu-manifest.json").read_text())
                recipe = json.loads(base64.b64decode(envelope["payload"]))
                record["verified_media_copies_released"] = reclaim_bundle(parts, recipe)
                assert record["verified_media_copies_released"] == recipe["archiveBytes"]
                record["offline_after_cleanup_plus_gpu"] = size(program, runtime)
                record["cleanup_scope"] = "fixture helper only; runtime bytes verified separately; no GPU self-test simulated"
            records[tag] = record
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = measure({"baseline": args.baseline, "candidate": args.candidate}, args.runtime)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
