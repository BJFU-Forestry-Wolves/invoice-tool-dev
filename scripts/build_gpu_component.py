"""Build a portable runtime from original Windows wheels and an official CPython embed ZIP."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def sha(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def strip_installation_metadata(packages):
    # pip records absolute file:// wheel origins when installing local wheels.
    for metadata in packages.glob("*.dist-info"):
        origin = metadata / "direct_url.json"
        if not origin.is_file():
            continue
        origin.unlink()
        record = metadata / "RECORD"
        with record.open(encoding="utf8", newline="") as stream:
            rows = [row for row in csv.reader(stream) if row and row[0] != origin.relative_to(packages).as_posix()]
        with record.open("w", encoding="utf8", newline="") as stream:
            csv.writer(stream).writerows(rows)


def build(embed, wheels, destination, lock=None):
    files = [embed, *sorted(wheels.glob("*.whl"))]
    names = {file.name for file in files}
    if not all(any(name.startswith(prefix) for name in names) for prefix in (
            "paddlepaddle_gpu-3.2.0-", "paddleocr-3.7.0-", "paddlex-3.7.2-", "nvidia_cudnn_cu12-9.9.0.52-")):
        raise ValueError("Incomplete Windows GPU wheelhouse")
    fingerprints = {file.name: sha(file) for file in files}
    if lock and json.loads(lock.read_text(encoding="utf8")) != fingerprints:
        raise ValueError("Build input SHA-256 mismatch")
    destination.mkdir(parents=True, exist_ok=False)
    python = destination / "python"
    with zipfile.ZipFile(embed) as archive:
        for member in archive.infolist():
            if not member.filename.isascii() or Path(member.filename).name != member.filename or ":" in member.filename:
                raise ValueError("Unexpected CPython archive path")
            archive.extract(member, python)
    (python / "python311._pth").write_text("python311.zip\n.\nsite\n../app\nimport site\n", encoding="ascii")
    packages = python / "site"
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", "--no-compile",
                    "--target", str(packages), *map(str, files[1:])], check=True)
    strip_installation_metadata(packages)
    # pip's CLI launchers are generated for the build interpreter and are unused by the worker.
    for name in ("bin", "Scripts"):
        directory = packages / name
        if directory.is_dir() and directory.parent.resolve() == packages.resolve():
            shutil.rmtree(directory)
    app = destination / "app"
    shutil.copytree(ROOT / "order_date", app / "order_date", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ROOT / "task_progress.py", app / "task_progress.py")
    (destination / "build-inputs.json").write_text(json.dumps(fingerprints, indent=2), encoding="utf8")
    shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", destination / "THIRD_PARTY_NOTICES.md")
    shutil.copy2(ROOT / "docs/GPU_COMPONENT_NOTICES.md", destination / "GPU_COMPONENT_NOTICES.md")
    shutil.copy2(ROOT / "LICENSE", destination / "LICENSE")
    return fingerprints


if __name__ == "__main__":
    if sys.platform != "win32" or sys.version_info[:2] != (3, 11):
        raise SystemExit("Build requires Windows x64 Python 3.11")
    parser = argparse.ArgumentParser()
    parser.add_argument("embed", type=Path)
    parser.add_argument("wheelhouse", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lock", type=Path)
    args = parser.parse_args()
    build(args.embed.resolve(), args.wheelhouse.resolve(), args.output.resolve(), args.lock)
