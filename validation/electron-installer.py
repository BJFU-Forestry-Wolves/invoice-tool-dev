"""Exercise the SetupTest companions using temporary installation and data roots."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def setup_files(artifacts):
    standard, = artifacts.glob("*-standard-windows-x64-SetupTest.exe")
    offline, = artifacts.glob("*-offline-windows-x64-SetupTest.exe")
    return standard, offline


def run_setup(executable, *arguments, success=True):
    result = subprocess.run(
        [str(executable), *map(str, arguments)],
        capture_output=True, text=True, errors="replace", timeout=300,
    )
    if (result.returncode == 0) != success:
        raise AssertionError(f"{executable.name}: {result.returncode} {result.stderr}")
    return result.stderr


def validate(artifacts):
    standard, offline = setup_files(artifacts)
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

        run_setup(standard, "--test", root)
        with exe.open("rb") as executable:
            initial_hash = hashlib.file_digest(executable, "sha256").hexdigest()
        assert (resource / "cpu-models").is_dir()
        assert not (resource / "offline-gpu").exists()
        for folder in (models, gpu, downloads, validation):
            folder.mkdir(parents=True, exist_ok=True)
        keep = (models / "test-model", workspace)
        remove = (gpu / "test-runtime", downloads / "test-part", validation / "validation.json")
        for file in (*keep, *remove):
            file.write_text("synthetic installer test", encoding="utf-8")

        invalid = root / "corrupt-bundle"
        invalid.mkdir()
        fake_zip = invalid / standard.name.replace("-SetupTest.exe", ".zip")
        fake_zip.write_bytes(b"not the expected ZIP")
        fake_setup = invalid / standard.name
        shutil.copy2(standard, fake_setup)
        run_setup(fake_setup, "--test", root, success=False)
        with exe.open("rb") as executable:
            assert hashlib.file_digest(executable, "sha256").hexdigest() == initial_hash

        run_setup(offline, "--test", root)
        assert (resource / "offline-gpu" / "gpu-manifest.json").is_file()
        assert all(file.exists() for file in (*keep, *remove))

        run_setup(offline, "--test-remove", root, "keep")
        assert not install.exists()
        assert all(file.exists() for file in (*keep, *remove))
        run_setup(standard, "--test", root)
        run_setup(standard, "--test-remove", root, "clean")
        assert not install.exists()
        assert all(file.exists() for file in keep)
        assert not any(file.exists() for file in remove)
        assert not gpu.exists() and not downloads.exists()
    return {
        "standardInstall": True, "offlineUpgrade": True,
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
