"""Exercise the local library without real invoices or an OCR download."""

from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image

from studio.library import Library


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "data" / "library")
    try:
        yield lib
    finally:
        lib.close()


def sample(lib, tmp_path):
    path = tmp_path / "DEMO.png"
    Image.new("RGB", (16, 16), "white").save(path)
    ident = lib.add(path)["id"]
    lib.edit(
        ident,
        dict(
            number="DEMO-1234", date="2026-01-01", amount="12.34", seller="示例商店", purpose="测试用品"
        ),
    )
    return ident


def test_default_probe_does_not_export(library, tmp_path):
    downloads = tmp_path / "下载"
    downloads.mkdir()
    assert library.default_destination(downloads) == {"path": str(downloads), "fallback": False}
    assert not list(downloads.iterdir())
    assert not library.history()


def test_denied_mkdir_is_not_retried_and_fallback_requires_confirmation(library, tmp_path, monkeypatch):
    ident = sample(library, tmp_path)
    denied = tmp_path / "下载"
    denied.mkdir()
    original = Path.mkdir
    attempts = []

    def controlled_mkdir(path, *args, **kwargs):
        if path.parent == denied:
            attempts.append(path)
            raise PermissionError("DEMO")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", controlled_mkdir)
    suggestion = library.default_destination(denied)
    assert suggestion["fallback"] and len(attempts) == 1
    fallback = Path(suggestion["path"])
    assert not fallback.exists()
    with pytest.raises(ValueError, match="更改"):
        library.export([ident], denied)
    assert len(attempts) == 2
    assert not library.history() and not library.row(ident)["exported"]
    assert not list(denied.iterdir()) and not fallback.exists()
    events = []
    result = library.export([ident], fallback, progress=lambda *event: events.append(event))
    out = Path(result["path"])
    assert out.parent == fallback and len(library.history()) == 1
    assert (out / "summary.csv").exists() and len(list(out.rglob("*.png"))) == 1
    book = load_workbook(out / "报销顺序表.xlsx")
    rows = list(book.active.values)
    book.close()
    assert len(rows) == 2 and len(rows[0]) == 7
    assert rows[1][1] is None and rows[1][4] is None and rows[1][-1] == "1234"
    assert [event[0] for event in events] == ["正在校验原件", "正在复制附件", "正在写入报销表"]


def test_partial_export_is_rolled_back(library, tmp_path, monkeypatch):
    ident = sample(library, tmp_path)
    dest = tmp_path / "out"

    def fail(*args, **kwargs):
        raise PermissionError("DEMO")

    monkeypatch.setattr("studio.library.write_business_workbook", fail)
    with pytest.raises(ValueError, match="更改"):
        library.export([ident], dest)
    assert not list(dest.iterdir()) and not library.history()
    assert library.verified(library.row(ident)).is_file()
