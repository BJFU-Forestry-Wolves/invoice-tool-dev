import copy
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from order_date.cache_cleanup import CACHE_TABLES, clear_ocr_caches
from standalone.auto_link import auto_link, reassociate_all
from standalone.models import Workspace
from standalone.review import create_group, load_workspace, save_workspace
from standalone.workflow import run_standalone
from test_standalone import doc, ws, fake_ocr


def seed_cache(path):
    connection = sqlite3.connect(path)
    with connection:
        for table in CACHE_TABLES:
            column = "cache_key" if table == "item_region_ocr" else "file_hash"
            connection.execute(f"CREATE TABLE {table} ({column} TEXT)")
            connection.execute(f"INSERT INTO {table} VALUES ('same-file')")
        connection.execute("CREATE TABLE manual_data (value TEXT)")
        connection.execute("INSERT INTO manual_data VALUES ('keep')")
    return connection


def test_cleanup_clears_every_cache_namespace_but_preserves_other_data(tmp_path):
    path = tmp_path / "缓存 # %.sqlite3"
    connection = seed_cache(path)
    events = []
    result = clear_ocr_caches([path, path], events.append)
    assert result == dict(files=1, records=len(CACHE_TABLES), databases=1)
    assert all(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0 for table in CACHE_TABLES)
    assert connection.execute("SELECT value FROM manual_data").fetchone()[0] == "keep"
    assert events[-1]["current"] == events[-1]["total"] == 1
    assert clear_ocr_caches([path])["records"] == 0
    connection.close()
    absent = tmp_path / "absent.sqlite3"
    assert clear_ocr_caches([absent])["records"] == 0
    assert not absent.exists()


def test_cleanup_rolls_back_all_tables_and_databases_on_failure(tmp_path):
    a, b = tmp_path / "a.sqlite3", tmp_path / "b.sqlite3"
    first, second = seed_cache(a), seed_cache(b)
    with second:
        second.execute("CREATE TRIGGER fail_clear BEFORE DELETE ON files BEGIN SELECT RAISE(ABORT, 'cannot clear'); END")
    with pytest.raises(sqlite3.DatabaseError, match="cannot clear"):
        clear_ocr_caches([a, b])
    for connection in (first, second):
        assert all(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1 for table in CACHE_TABLES)
        connection.close()


def test_cleanup_locked_database_changes_nothing(tmp_path):
    path = tmp_path / "locked.sqlite3"
    connection = seed_cache(path)
    connection.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            clear_ocr_caches([path])
        assert connection.execute("SELECT COUNT(*) FROM ocr_results").fetchone()[0] == 1
    finally:
        connection.rollback()
        connection.close()


def test_rebuild_ignores_old_groups_and_rejections_but_keeps_manual_fields(ws):
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    group = create_group(ws, [order.file_id, invoice.file_id])
    ws.business_metadata[group.group_id] = {"purpose": "人工用途", "uploader": "测试"}
    ws.rejected = [[order.file_id, invoice.file_id]]
    order.overrides = {"kind": "order", "order_paid_amount": "113.00", "items": ["人工商品"]}
    group.signatures[order.file_id] = order.signature
    excluded = doc(ws, "excluded.png", "order")
    excluded.excluded = True
    before = [copy.deepcopy(d.__dict__) for d in ws.documents]
    assert auto_link(ws) == []
    result = reassociate_all(ws)
    assert len(result["created"]) == 1 and ws.groups[0].group_id != group.group_id
    assert before == [d.__dict__ for d in ws.documents]
    assert load_workspace(Path(result["backup"])).rejected
    assert ws.association_history[-1]["groups"][0]["group_id"] == group.group_id
    assert not ws.rejected
    assert ws.business_metadata[order.file_id]["purpose"] == "人工用途"
    assert result["unmatched"] == {"order": 0, "invoice": 0}
    assert "已人工排除" in ws.association_diagnostics[excluded.file_id][0]


def test_rebuild_cannot_force_amount_conflicts(ws):
    ws.association_settings["mode"] = "strict"
    order = doc(ws, "order.png", "order", order_numbers=["1234567890"])
    invoice = doc(ws, "invoice.pdf", "invoice", order_numbers=["1234567890"], invoice_amount="114")
    create_group(ws, [order.file_id, invoice.file_id])
    result = reassociate_all(ws)
    assert not result["created"] and not ws.groups
    assert result["unmatched"] == {"order": 1, "invoice": 1}
    assert any("不一致" in reason for reason in ws.association_diagnostics[order.file_id])
    restored = Workspace.from_payload(ws.payload())
    assert restored.association_history == ws.association_history


def test_scan_auto_links_after_entire_batch_and_cache_clear_keeps_review(fake_ocr):
    options, calls = fake_ocr
    for name in ("order.png", "invoice.pdf", "fail.png"):
        (options.input_dir / name).write_bytes(name.encode())
    events = []
    first = run_standalone(options, events.append)
    assert len(first.groups) == 1
    assert max(i for i, e in enumerate(events) if e["stage"] == "rules") < min(i for i, e in enumerate(events) if e["stage"] == "associate")
    group_id = first.groups[0].group_id
    for document in first.documents:
        if document.kind in ("order", "invoice"):
            document.reviewed = True
            document.overrides["items"] = ["人工商品"]
            first.groups[0].signatures[document.file_id] = document.signature
    first.groups[0].confirmation_method = "manual"
    first.rejected = [["preserved-order", "preserved-invoice"]]
    save_workspace(first)
    cache_before = len(calls)
    cached = run_standalone(options)
    assert len(calls) == cache_before
    assert cached.groups[0].group_id == group_id and cached.groups[0].confirmed
    clear_ocr_caches([Path(first.cache_path)])
    third = run_standalone(options)
    assert len(calls) == cache_before * 2
    assert third.groups[0].group_id == group_id and third.groups[0].confirmed
    assert third.rejected == first.rejected
    assert all(d.reviewed and d.overrides["items"] == ["人工商品"] for d in third.documents if d.kind in ("order", "invoice"))


def test_scan_can_disable_auto_and_never_accepts_competing_orders(fake_ocr):
    options, _ = fake_ocr
    for name in ("order.png", "invoice.pdf"):
        (options.input_dir / name).write_bytes(name.encode())
    assert not run_standalone(replace(options, auto_associate=False)).groups
    (options.input_dir / "order2.png").write_bytes(b"different order")
    workspace = run_standalone(options)
    assert not workspace.groups
    assert any("多个候选" in reason for reasons in workspace.association_diagnostics.values() for reason in reasons)


def test_cli_association_switches_are_exclusive():
    from standalone_cli import parse_args
    for pair in (("--auto-associate", "--reassociate-all"), ("--no-auto-associate", "--reassociate-all")):
        with pytest.raises(SystemExit):
            parse_args(["--workspace", "workspace.json", *pair])


def test_cli_scan_default_auto_and_workspace_default_preserves_rejection(fake_ocr):
    from standalone_cli import main
    options, calls = fake_ocr
    for name in ("order.png", "invoice.pdf"):
        (options.input_dir / name).write_bytes(name.encode())
    assert main(["--input-dir", str(options.input_dir), "--output-dir", str(options.output_dir)]) == 0
    path = options.output_dir / "复核工作区.json"
    workspace = load_workspace(path)
    assert len(workspace.groups) == 1
    assert not any(d.reviewed for d in workspace.documents)
    pair = workspace.groups[0].file_ids
    workspace.groups = []
    workspace.rejected = [pair]
    save_workspace(workspace)
    assert main(["--workspace", str(path)]) == 0
    assert not load_workspace(path).groups
    assert main(["--workspace", str(path), "--auto-associate"]) == 0
    assert not load_workspace(path).groups
    assert main(["--workspace", str(path), "--reassociate-all"]) == 0
    rebuilt = load_workspace(path)
    assert len(rebuilt.groups) == 1 and rebuilt.association_history
    assert len(calls) == 2
