"""Exercise the SetupTest companions using temporary installation and data roots."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def run_setup(executable, *arguments, success=True):
    result = subprocess.run(
        [str(executable), *map(str, arguments)],
        capture_output=True, text=True, errors="replace", timeout=300,
    )
    if (result.returncode == 0) != success:
        raise AssertionError(f"{executable.name}: {result.returncode} {result.stderr}")
    return result.stderr


def validate(artifacts):
    original, = artifacts.glob("*-standard-windows-x64-SetupTest.exe")
    with tempfile.TemporaryDirectory(prefix="invoice-setup-test-") as temp:
        root = Path(temp).resolve()
        if root.parent != Path(tempfile.gettempdir()).resolve():
            raise ValueError("Expected an isolated Windows temporary directory")
        install = root / "Programs" / "InvoicePlatformWorkbench"
        resource = install / "resources"
        data = root / "InvoiceAttachmentTool"
        models = data / "models"
        gpu = data / "runtimes" / "gpu"
        downloads = data / "runtimes" / "downloads"
        validation = data / "hardware"
        workspace = root / "synthetic-workspace.txt"
        exe = install / "InvoicePlatformSpike.exe"

        standard = root / "single-file.exe"
        shutil.copy2(original, standard)
        assert list(root.iterdir()) == [standard]
        run_setup(standard, "--test", root)
        assert (install / "卸载工作台.exe").stat().st_size < 1024 * 1024
        with exe.open("rb") as executable:
            initial_hash = hashlib.file_digest(executable, "sha256").hexdigest()
        assert (resource / "ocr-models" / "conversion.json").is_file()
        assert not (resource / "offline-gpu").exists()
        for folder in (models, gpu, downloads, validation):
            folder.mkdir(parents=True, exist_ok=True)
        keep = (models / "test-model", workspace)
        remove = (gpu / "test-runtime", downloads / "test-part", validation / "validation.json")
        for file in (*keep, *remove):
            file.write_text("synthetic installer test", encoding="utf-8")

        invalid = root / "corrupt-bundle"
        invalid.mkdir()
        fake_setup = invalid / standard.name
        shutil.copy2(standard, fake_setup)
        # Locate the embedded ZIP using its first 256 bytes, then damage its payload.
        import mmap
        with next(artifacts.glob("*-standard-windows-x64.zip")).open("rb") as source:
            header = source.read(256)
        with fake_setup.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as image:
            offset = image.find(header)
            assert offset >= 0
            image[offset + 255] ^= 1
        run_setup(fake_setup, "--test", root, success=False)
        with exe.open("rb") as executable:
            assert hashlib.file_digest(executable, "sha256").hexdigest() == initial_hash

        run_setup(standard, "--test", root)
        assert (resource / "ocr-models" / "conversion.json").is_file()
        assert all(file.exists() for file in (*keep, *remove))

        run_setup(standard, "--test-remove", root, "keep")
        assert not install.exists()
        assert all(file.exists() for file in (*keep, *remove))
        run_setup(standard, "--test", root)
        run_setup(standard, "--test-remove", root, "clean")
        assert not install.exists()
        assert all(file.exists() for file in keep)
        assert not any(file.exists() for file in remove)
        assert not gpu.exists() and not downloads.exists()
    return {
        "standardInstall": True, "singleFileUpgrade": True,
        "invalidBundlePreservedInstallation": True,
        "uninstallKeepGpu": True, "uninstallRemoveGpu": True,
        "workspaceAndModelsPreserved": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = json.dumps(validate(args.artifacts.resolve()), indent=2) + "\n"
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    print(report, end="")
