"""Portable hosts and boundaries, using synthetic files only."""
import ast
import json
from pathlib import Path

from PIL import Image
import pytest

from invoice_core.batch import run_batch
from invoice_core.devices import create_engine
from invoice_core.errors import CoreError
from invoice_core.storage import MemoryStore
from invoice_core.tasks import TaskContext


def test_no_host_imports_in_core_or_cli():
    repo = Path(__file__).resolve().parents[1]
    banned = {"desktop", "studio", "fastapi", "sqlalchemy", "tkinter", "platform_app", "PyQt6", "PySide6"}
    for package in ("invoice_core", "invoice_cli"):
        for source in (repo / package).rglob("*.py"):
            tree = ast.parse(source.read_text("utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    imports = [node.module]
                else:
                    continue
                for name in imports:
                    assert name.split(".")[0] not in banned, (source, name)
                    if package == "invoice_cli":
                        assert name.split(".")[0] not in {"standalone", "order_date", "payment_info"}


def test_rescan_and_cancel_preserve_revision_and_manual_clear(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    Image.new("RGB", (60, 60)).save(root / "a.png")
    (root / "a.json").write_text(json.dumps({"pages": [["电子发票（普通发票）", "发票号码：12345678"]]}))
    engine = create_engine("fixture")
    store = MemoryStore()
    run_batch(root, tmp_path / "one", engine, TaskContext(), store=store,
              edits={"a.png": {"number": "", "purpose": "manual"}})
    result = run_batch(root, tmp_path / "two", engine, TaskContext(), store=store)
    assert result["items"][0]["fields"]["number"] == ""
    assert result["items"][0]["fields"]["purpose"] == "manual"
    assert "请补充用途" not in result["items"][0]["issues"]
    assert any("发票号码" in issue for issue in result["items"][0]["issues"])
    before = store.get("a.png")
    assert before.fields["number"].detected == "12345678"
    stages = []
    context = TaskContext(lambda event: stages.append(event.stage), lambda: "export" in stages)
    with pytest.raises(CoreError) as error:
        run_batch(root, tmp_path / "three", engine, context, store=store,
                  edits={"a.png": {"purpose": "should roll back"}})
    assert error.value.code == "CANCELLED"
    assert store.get("a.png") == before
    assert not (tmp_path / "three").exists()


def test_worker_aliases_and_mutating_replay(tmp_path):
    from studio.library import Library
    from studio.worker import make_session

    image = tmp_path / "sample.png"
    Image.new("RGB", (100, 100)).save(image)
    library = Library(tmp_path / "library")
    try:
        session = make_session(library)
        def send(method, payload, key="import", seq=1):
            return session.handle(dict(v=1, task_id=key, seq=seq, method=method, payload=payload))
        caps = send("system.capabilities", {}, "info")["result"]
        assert "recognition.run" in caps["methods"]
        first = send("document.import", {"path": str(image)})
        assert not first["result"]["duplicate"]
        assert send("document.import", {"path": str(image)}, seq=2) == dict(first, seq=2)
        assert send("document.import", {"path": "different"})["code"] == "CONFLICT"
        assert send("recognition.run", {"engine": "other"}, "ocr")["code"] == "ENGINE_UNAVAILABLE"
        assert len(library.listing()) == 1
    finally:
        library.close()


def test_unavailable_device_never_changes_engine():
    with pytest.raises(CoreError) as exc:
        create_engine("fixture", device="gpu:0")
    assert exc.value.code == "ENGINE_UNAVAILABLE"
