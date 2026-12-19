"""End-to-end portable CLI checks using only synthetic local inputs."""
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from openpyxl import load_workbook
from PIL import Image


REPO = Path(__file__).resolve().parents[1]
NUMBER = "12345678"
AMOUNT = Decimal("12.34")
PURPOSE = "合成用途"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def make_fixture(path):
    Image.new("RGB", (120, 80), "white").save(path)
    write_json(path.with_suffix(".json"), {
        "pages": [[
            "电子发票（普通发票）",
            f"发票号码：{NUMBER}",
            "价税合计（小写）￥12.34",
        ]],
    })


class CliSmoke:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.input = self.root / "input"
        self.input.mkdir()
        self.invoice = self.input / "a.png"
        make_fixture(self.invoice)
        self.edits = self.root / "edits.json"
        write_json(self.edits, {"a.png": {"purpose": PURPOSE}})

        # A separate subprocess ensures the module really runs headlessly.
        # Detect attempted GUI imports even if the CLI suppresses ImportError.
        guard_dir = self.root / "guard"
        guard_dir.mkdir()
        (guard_dir / "sitecustomize.py").write_text(
            """
import importlib.abc
import os
from pathlib import Path
import sys

Path(os.environ["INVOICE_SMOKE_GUARD_STARTED"]).touch()

class GuiImportGuard(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {
            "tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6",
            "wx", "pythoncom", "win32com", "invoice_attachment_gui", "desktop",
        }:
            with open(os.environ["INVOICE_SMOKE_GUI_IMPORTS"], "a", encoding="utf-8") as log:
                log.write(fullname + "\\n")
            raise ImportError("Desktop imports disabled by portable smoke test: " + fullname)

sys.meta_path.insert(0, GuiImportGuard())
""",
            encoding="utf-8",
        )
        self.guard_started = guard_dir / "started"
        self.gui_imports = guard_dir / "attempts"
        self.env = os.environ.copy()
        self.env.pop("DISPLAY", None)
        self.env.pop("WAYLAND_DISPLAY", None)
        self.env["PYTHONUTF8"] = "1"
        self.env["PYTHONIOENCODING"] = "utf-8"
        self.env["INVOICE_SMOKE_GUARD_STARTED"] = str(self.guard_started.resolve())
        self.env["INVOICE_SMOKE_GUI_IMPORTS"] = str(self.gui_imports.resolve())
        old_pythonpath = self.env.get("PYTHONPATH")
        self.env["PYTHONPATH"] = os.pathsep.join(
            [str(guard_dir.resolve())] + ([old_pythonpath] if old_pythonpath else [])
        )

    def command(self, *args, success=True):
        self.guard_started.unlink(missing_ok=True)
        self.gui_imports.unlink(missing_ok=True)
        result = subprocess.run(
            [sys.executable, "-m", "invoice_cli", *(str(arg) for arg in args)],
            cwd=REPO,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
        )
        diagnostics = f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        assert self.guard_started.exists(), diagnostics
        assert not self.gui_imports.exists(), self.gui_imports.read_text(encoding="utf-8")
        if success:
            assert result.returncode == 0, diagnostics
        else:
            assert result.returncode != 0, diagnostics
        return result

    def run(self, output, *args, success=True):
        return self.command(
            "run", "--input", self.input, "--engine", "fixture",
            "--output", output, *args, success=success,
        )


def result_item(output):
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["name"] == "a.png"
    assert item["engine"] == "fixture"
    assert isinstance(item["issues"], list)
    assert {"number", "amount", "purpose"} <= item["fields"].keys()
    return item


def field(item, name):
    value = item["fields"][name]
    if isinstance(value, dict):
        return value["value"]
    return value


def matches_amount(value):
    try:
        return Decimal(str(value)) == AMOUNT
    except InvalidOperation:
        return False


def find_report_row(output):
    workbook = load_workbook(output / "report.xlsx", data_only=True, read_only=True)
    try:
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows(values_only=True):
                if PURPOSE in row:
                    return sheet.title, row
    finally:
        workbook.close()
    raise AssertionError("Manual purpose is missing from report.xlsx")


def check_capabilities(root):
    smoke = CliSmoke(root)
    capabilities = json.loads(smoke.command("capabilities").stdout)
    engines = {engine["id"]: engine["available"] for engine in capabilities["engines"]}
    assert {"rapid", "onnx", "fixture", "legacy"} <= engines.keys()
    assert all(isinstance(available, bool) for available in engines.values())
    assert engines["fixture"]


def check_review_and_report(root):
    smoke = CliSmoke(root)
    reviewed = root / "reviewed"
    smoke.run(reviewed, "--edits", smoke.edits)
    item = result_item(reviewed)
    assert str(field(item, "number")) == NUMBER
    assert matches_amount(field(item, "amount"))
    assert field(item, "purpose") == PURPOSE
    sheet, row = find_report_row(reviewed)
    number_columns = [i for i, value in enumerate(row) if str(value) == NUMBER]
    assert number_columns, row
    assert any(matches_amount(value) for value in row), row

    cleared = root / "cleared"
    write_json(smoke.edits, {"a.png": {"purpose": PURPOSE, "number": ""}})
    smoke.run(cleared, "--edits", smoke.edits)
    item = result_item(cleared)
    assert field(item, "number") == ""
    assert matches_amount(field(item, "amount"))
    assert field(item, "purpose") == PURPOSE
    cleared_sheet, cleared_row = find_report_row(cleared)
    assert cleared_sheet == sheet
    for column in number_columns:
        assert cleared_row[column] in (None, ""), cleared_row
    assert any(matches_amount(value) for value in cleared_row), cleared_row


def snapshot_outputs(output):
    return {
        path.relative_to(output): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in output.rglob("*") if path.is_file()
    }


def check_retries(root):
    smoke = CliSmoke(root)
    output = root / "output"
    args = ("--task-id", "synthetic-task-001", "--edits", smoke.edits)
    smoke.run(output, *args)
    result_item(output)

    # Fix timestamps to distinguish a rewrite from a no-op on coarse filesystems.
    for path in output.rglob("*"):
        if path.is_file():
            os.utime(path, (1_700_000_000, 1_700_000_000))
    original = snapshot_outputs(output)
    smoke.run(output, *args)
    assert snapshot_outputs(output) == original

    write_json(smoke.edits, {"a.png": {"purpose": "另一合成用途"}})
    smoke.run(output, *args, success=False)
    assert snapshot_outputs(output) == original

    write_json(smoke.edits, {"a.png": {"purpose": PURPOSE}})
    Image.new("RGB", (120, 80), "gray").save(smoke.invoice)
    smoke.run(output, *args, success=False)
    assert snapshot_outputs(output) == original


def check_failure_is_atomic(root):
    smoke = CliSmoke(root)
    broken = smoke.input / "z.png"
    make_fixture(broken)
    broken.with_suffix(".json").write_text("{broken", encoding="utf-8")
    output = root / "failed"
    smoke.run(output, success=False)
    assert not output.exists(), list(output.iterdir()) if output.is_dir() else output


def main():
    with tempfile.TemporaryDirectory(prefix="invoice-portable-smoke-") as directory:
        root = Path(directory)
        check_capabilities(root / "capabilities")
        check_review_and_report(root / "review")
        check_retries(root / "retries")
        check_failure_is_atomic(root / "failure")
    print("Portable CLI smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
