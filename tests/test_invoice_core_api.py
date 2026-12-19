import ast
import hashlib
from pathlib import Path

import pytest

from invoice_core import files, models, preview, recognition, reports
from order_date import hashing
from order_date.models import OCRPage, OCRTextBlock
from standalone import business_export, models as legacy_models, source_preview


def _page(index, *texts):
    return OCRPage(index, tuple(
        OCRTextBlock(text, text, 1.0, (), index) for text in texts
    ))


@pytest.mark.parametrize(("pages", "expected"), [
    (
        (_page(0, "商品明细"), _page(2, "电子发票（", "增值税 普通发票）")),
        {"value": "增值税电子普通发票", "page_index": 2,
         "evidence": "电子发票（增值税普通发票）"},
    ),
    ((), {"value": None}),
    ((_page(4, "商品明细"),), {"value": None}),
])
def test_invoice_type_contract(pages, expected):
    assert recognition.detect_invoice_type(pages) == expected
    assert business_export._invoice_type(pages) == expected


def test_preview_exports_preserve_legacy_symbols():
    for name in ("SourceRenderer", "SourceReference", "ProblemAnchor", "project_box"):
        assert getattr(preview, name) is getattr(source_preview, name)

    anchor = preview.ProblemAnchor(
        "items", "example", 0, (20, 20, 60, 60), "pdf_top_left", (200, 300), 90
    )
    assert preview.project_box(anchor, 300, 200) == (240, 20, 280, 60)


def test_workspace_and_reports_contract():
    assert models.Workspace is legacy_models.Workspace
    assert models.Document is legacy_models.Document
    document = models.Document(
        "F1", "digest", [], kind="invoice", reviewed=True,
        detected={"invoice_number": "12345678", "invoice_amount": "12.34"},
    )
    workspace = models.Workspace("input", "output", "cache", documents=[document])
    assert workspace.document("F1") is document
    assert reports.validate_settings({}) == business_export.validate_settings({})
    with pytest.raises(ValueError):
        reports.validate_settings({"columns": []})

    rows = reports.business_rows(workspace)
    assert rows == business_export.business_rows(workspace)
    assert len(rows) == 1
    assert rows[0]["values"]["发票单号后四位"] == "5678"


def test_file_hash_contract(tmp_path):
    path = tmp_path / "example.bin"
    path.write_bytes(b"example")
    expected = hashlib.sha256(b"example").hexdigest()
    assert files.sha256_path(path, chunk_size=2) == expected
    assert hashing.sha256_path(path, chunk_size=2) == expected


@pytest.mark.parametrize("module", [
    "studio/reader.py", "studio/library.py",
    "platform_app/api.py", "platform_app/tasks.py",
    "platform_app/storage.py", "platform_app/vlm.py",
])
def test_shared_import_boundaries(module):
    path = Path(__file__).resolve().parents[1] / module
    tree = ast.parse(path.read_text(encoding="utf-8"))
    blocked = {"standalone", "order_date", "payment_info", "rename_invoices_orders"}
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imports.append((node.lineno, node.module))
    if module.startswith("studio/"):
        violations = [(line, name) for line, name in imports if name.split(".")[0] in blocked]
    else:
        migrated = {
            "standalone.models", "standalone.business_export", "standalone.sequence",
            "standalone.source_preview", "order_date.hashing",
        }
        violations = [(line, name) for line, name in imports if name in migrated]
    assert not violations
