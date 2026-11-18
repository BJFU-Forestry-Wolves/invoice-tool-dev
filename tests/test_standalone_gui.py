import queue
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import pytest

import invoice_attachment_gui as gui
from standalone.gui import StandalonePanel
from test_standalone import doc
from standalone.models import Workspace


@pytest.fixture(scope="module")
def gui_application():
    # Reuse one Tcl interpreter: repeated Tk destruction can fail to initialize
    # tcl_findLibrary in this Windows Python installation.
    patcher = pytest.MonkeyPatch()
    patcher.setattr(gui, "inspect_models", lambda: SimpleNamespace(ready=True, message="DEMO模型就绪"))
    patcher.setattr(gui, "read_preferences", lambda: {})
    try:
        application = gui.InvoiceAttachmentApp()
    except tk.TclError as error:
        pytest.skip(f"Tk display is not available: {error}")
    application.withdraw()
    yield application
    application.destroy()
    patcher.undo()


@pytest.fixture
def app(gui_application):
    yield gui_application
    gui_application.withdraw()


def finish_background(app):
    while app.running:
        event,payload=app.event_queue.get(timeout=10)
        if event=="progress": app._update_progress(payload)
        elif event=="standalone_done": app.standalone_page.finish(payload)
        elif event=="error": raise AssertionError(payload)


def wait_gui(app, predicate, timeout=4):
    import time
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.update()
        time.sleep(.005)
    assert predicate(), "GUI operation did not finish"


def finish_preview(app, preview):
    wait_gui(app, lambda: preview.photo is not None and preview.resize_future is None
             and preview.resize_pending is None and preview.draw_request is None)


@pytest.fixture(params=[False, True], ids=["embedded", "large"])
def synthetic_preview(app, request, monkeypatch):
    import gc
    from PIL import Image
    from standalone.preview_panel import PreviewPanel
    from standalone.source_preview import ProblemAnchor
    owner = SimpleNamespace(**{name: lambda *args: None for name in
        ("edit", "confirm", "next_problem", "relocate_source")})
    # Collect earlier test widgets on the Tk thread before starting workers.
    gc.collect()
    window = tk.Toplevel(app)
    window.geometry("800x800")
    preview = PreviewPanel(window, owner, large=request.param)
    preview.pack(fill="both", expand=True)
    app.update()
    preview.image = Image.new("RGB", (1700, 2400), "white")
    preview.anchor = ProblemAnchor("items", "test", bbox=(100, 100, 300, 400),
        coordinate_space="display_top_left", page_size=(1700, 2400), rotation=0)
    yield preview
    if window.winfo_exists():
        window.destroy()
    # Test callbacks can capture bound widget methods and form cycles.
    monkeypatch.undo()
    gc.collect()


def test_preview_resize_debounces_and_reuses_photo_and_canvas(app, synthetic_preview, monkeypatch):
    preview = synthetic_preview
    calls = []
    original = preview.resample
    def resample(*args):
        calls.append(args[2])
        return original(*args)
    monkeypatch.setattr(preview, "resample", resample)
    for _ in range(30):
        preview.draw(delay=80)
    assert not calls
    finish_preview(app, preview)
    assert len(calls) == 1
    photo, items = preview.photo, preview.canvas.find_all()
    preview.draw()
    assert preview.photo is photo
    assert preview.canvas.find_all() == items
    assert len(calls) == 1
    preview.scale(1.25)
    finish_preview(app, preview)
    assert len(calls) == 2
    assert preview.canvas.find_all() == items


def test_preview_worker_keeps_ui_alive_and_only_displays_latest(app, synthetic_preview, monkeypatch):
    import threading
    preview = synthetic_preview
    started, release = threading.Event(), threading.Event()
    calls, threads = [], []
    original = preview.resample
    def resample(*args):
        calls.append(args[2])
        threads.append(threading.get_ident())
        started.set()
        assert release.wait(4)
        return original(*args)
    monkeypatch.setattr(preview, "resample", resample)
    displayed = []
    apply = preview.apply_draw
    def record(request, scaled):
        displayed.append((request[0], threading.get_ident()))
        apply(request, scaled)
    monkeypatch.setattr(preview, "apply_draw", record)
    try:
        preview.draw()
        assert started.wait(1)
        for _ in range(20):
            preview.scale(1.01)
        heartbeat = []
        app.after(10, lambda: heartbeat.append(True))
        wait_gui(app, lambda: bool(heartbeat))
        assert len(calls) == 1 and not displayed
        latest = preview.draw_version
        release.set()
        finish_preview(app, preview)
        assert len(calls) == 2
        assert displayed == [(latest, threading.get_ident())]
        assert all(t != threading.get_ident() for t in threads)
        assert preview.photo.width() == calls[-1][0]
        assert preview.photo.height() == calls[-1][1]
    finally:
        release.set()


def test_preview_clear_and_close_discard_running_result(app, synthetic_preview, monkeypatch):
    import threading
    preview = synthetic_preview
    started, release = threading.Event(), threading.Event()
    original = preview.resample
    def resample(*args):
        started.set()
        assert release.wait(4)
        return original(*args)
    monkeypatch.setattr(preview, "resample", resample)
    try:
        preview.draw()
        assert started.wait(1)
        preview.clear()
        release.set()
        wait_gui(app, lambda: preview.resize_future is None)
        assert preview.photo is None and not preview.canvas.find_all()
        started.clear()
        release.clear()
        from PIL import Image
        preview.image = Image.new("RGB", (100, 200))
        preview.draw()
        assert started.wait(1)
        future = preview.resize_future[1]
        preview.draw(delay=80)
        window = preview.master
        window.destroy()
        assert preview.closed and preview.resize_pending is None
        release.set()
        future.result(timeout=4)
        preview.poll_draw()
        app.update()
        assert preview.photo is None and preview.draw_request is None
    finally:
        release.set()


def test_preview_window_resize_region_highlight_and_restore(app, synthetic_preview):
    import sys
    preview = synthetic_preview
    preview.draw()
    finish_preview(app, preview)
    window = preview.master
    for geometry in ("900x850", "700x700", "850x800"):
        window.geometry(geometry)
        app.update()
        finish_preview(app, preview)
        assert preview.photo.width() <= preview.canvas.winfo_width()-10
        assert preview.canvas.itemcget("source-highlight", "state") != "hidden"
    if sys.platform == "win32":
        window.state("zoomed")
        app.update()
        finish_preview(app, preview)
        window.state("normal")
        app.update()
        finish_preview(app, preview)
    preview.toggle_region()
    finish_preview(app, preview)
    assert preview.region
    # Crop is (75, 75, 325, 425); highlight retains the same evidence frame.
    scale = min(max(50, preview.canvas.winfo_width()-12)/250,
                max(50, preview.canvas.winfo_height()-12)/350)
    assert preview.canvas.coords("source-highlight") == pytest.approx(
        [25*scale+6, 25*scale+6, 225*scale+6, 325*scale+6])


def test_preview_resample_failure_can_retry(app, synthetic_preview, monkeypatch):
    preview = synthetic_preview
    original = preview.resample
    def fail(*args):
        raise ValueError("synthetic resample failure")
    monkeypatch.setattr(preview, "resample", fail)
    preview.draw()
    wait_gui(app, lambda: "synthetic resample failure" in preview.message.get())
    assert preview.photo is None
    monkeypatch.setattr(preview, "resample", original)
    preview.draw()
    finish_preview(app, preview)


def test_two_tabs_have_isolated_inputs_and_minimum_size_scrolls(app):
    assert len(app.notebook.tabs()) == 2
    assert app.notebook.tab(0, "text") == "表格关联整理"
    assert "无需 CSV" in app.notebook.tab(1, "text")
    app.csv_path.set("table.csv")
    app.output_dir.set("table-output")
    panel = app.standalone_page
    panel.input_dir.set("standalone-input")
    panel.output_dir.set("standalone-output")
    app.notebook.select(app.standalone_scroll)
    assert app.csv_path.get() == "table.csv" and app.output_dir.get() == "table-output"
    app.deiconify()
    app.geometry(f"{round(760 * app.ui_scale)}x{round(620 * app.ui_scale)}")
    app.update()
    canvas = app.standalone_scroll.canvas
    assert canvas.cget("scrollregion")
    assert panel.winfo_width() <= app.winfo_width()
    assert panel.source_panel.winfo_width() > 300
    assert app.start_button.winfo_rooty() + app.start_button.winfo_height() <= app.winfo_rooty() + app.winfo_height()
    app.notebook.select(app.table_page)
    app.update()
    assert app.table_page.canvas.cget("scrollregion")


def test_device_setting_shared_persisted_and_locked_during_task(app, monkeypatch):
    saved = []
    monkeypatch.setattr(gui, "write_preferences", saved.append)
    app.ocr_device.set("独显")
    app._save_preferences()
    assert saved[-1]["ocr_device"] == "独显"
    app._begin_task("测试设备设置", ("ocr",))
    assert str(app.device_combo.cget("state")) == "disabled"
    assert app.task_device == "独显"
    app._reset_running_state()
    assert str(app.device_combo.cget("state")) == "readonly"
    app.ocr_device.set("自动")


def test_shared_start_dispatch_and_task_mutex(app, monkeypatch):
    starts = []
    monkeypatch.setattr(app.standalone_page, "start_scan", lambda: starts.append("standalone"))
    app.notebook.select(app.standalone_scroll)
    app._start_processing()
    assert starts == ["standalone"]
    app.running = True
    app._start_processing()
    assert starts == ["standalone"]
    assert not app.standalone_page._ready(False)
    app.running = False
    app.model_downloading = True
    app._start_processing()
    assert starts == ["standalone"]
    app.model_downloading = False


def test_standalone_tree_filters_search_and_manual_confirm(app, tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    workspace = Workspace(str(root), str(tmp_path / "output"), str(tmp_path / "cache.sqlite3"))
    order = doc(workspace, "order.png", "order")
    invoice = doc(workspace, "invoice.pdf", "invoice")
    panel = app.standalone_page
    panel.workspace = workspace
    panel.input_dir.set(workspace.input_root)
    panel.output_dir.set(workspace.output_root)
    panel.output_dir.set(workspace.output_root)
    panel.refresh()
    assert len(panel.files.get_children()) == 2
    assert panel.proposals.get_children()
    assert panel.files.heading("paid", "text") == "订单实付款"
    assert panel.files.set(order.file_id, "paid") == "113.00"
    assert panel.files.set(order.file_id, "amount") == ""
    panel.kind_filter.set("发票")
    panel.refresh()
    assert panel.files.get_children() == (invoice.file_id,)
    panel.kind_filter.set("全部类型")
    panel.search.set("order.png")
    assert panel.files.get_children() == (order.file_id,)
    panel.search.set("")
    panel.files.selection_set(order.file_id)
    panel.confirm()
    finish_background(app)
    assert panel.workspace.document(order.file_id).reviewed
    panel.state_filter.set("已确认")
    panel.refresh()
    assert panel.files.get_children() == (order.file_id,)


def test_background_worker_uses_main_thread_completion(app):
    panel = app.standalone_page
    completed = []
    panel._launch(lambda: 42, completed.append)
    assert app.running
    event, payload = app.event_queue.get(timeout=5)
    while event=="progress":
        app._update_progress(payload)
        event,payload=app.event_queue.get(timeout=5)
    assert event == "standalone_done"
    assert not completed
    panel.finish(payload)
    assert completed == [42] and not app.running


def test_shared_progress_persists_unknown_stage_and_ignores_old_task(app):
    first=app._begin_task("自动关联",("verify","associate","save"))
    app._update_progress(dict(task_id=first.task_id,stage="verify",current=1,total=2,overall=15,elapsed=2))
    assert app.progress["value"]==15
    app._update_progress(dict(task_id=first.task_id,stage="model_init",current=0,total=0,overall=15,indeterminate=True))
    assert str(app.progress["mode"])=="indeterminate"
    second=app._begin_task("导出",("copy","excel","save"))
    before=app.status_text.get()
    app._update_progress(dict(task_id=first.task_id,stage="complete",finished=True,overall=100))
    assert app.status_text.get()==before
    app._update_progress(dict(task_id=second.task_id,stage="copy",current=2,total=4,overall=20,current_file="test.pdf"))
    assert "2/4" in app.progress_text.get() and "test.pdf" in app.progress_text.get()
    app._reset_running_state()
    assert app.progress["value"]==100
    assert app.progress.winfo_manager()=="grid"
    assert "已完成" in app.status_text.get()


def test_tab_preferences_save_and_restore_independently(app, monkeypatch):
    stored = []
    monkeypatch.setattr(gui, "write_preferences", stored.append)
    app.csv_path.set("table.csv")
    app.output_dir.set("table-output")
    app.standalone_page.input_dir.set("independent-input")
    app.standalone_page.output_dir.set("independent-output")
    app.standalone_page.force.set(True)
    app.notebook.select(app.standalone_scroll)
    app._save_preferences()
    app.csv_path.set("")
    app.output_dir.set("")
    app.standalone_page.input_dir.set("")
    app.standalone_page.output_dir.set("")
    app.standalone_page.force.set(False)
    monkeypatch.setattr(gui, "read_preferences", lambda: stored[0])
    app._restore_preferences()
    assert app.csv_path.get() == "table.csv"
    assert app.output_dir.get() == "table-output"
    assert app.standalone_page.input_dir.get() == "independent-input"
    assert app.standalone_page.output_dir.get() == "independent-output"
    assert app.standalone_page.force.get()


def review_workspace(app, tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    workspace = Workspace(str(root), str(tmp_path / "output"), "cache")
    first = doc(workspace, "first.png", "order")
    second = doc(workspace, "second.pdf", "invoice")
    panel = app.standalone_page
    panel.workspace = workspace
    panel.kind_filter.set("全部类型")
    panel.input_dir.set(workspace.input_root)
    panel.output_dir.set(workspace.output_root)
    panel.state_filter.set("全部状态")
    panel.search.set("")
    panel.refresh()
    panel.files.selection_set(first.file_id)
    panel.show_details()
    return panel, first, second


def test_group_audit_window_counts_members_reuses_window_and_locates(app, tmp_path, monkeypatch):
    from standalone.auto_link import auto_link
    panel, order, invoice = review_workspace(app, tmp_path)
    auto_link(panel.workspace)
    panel.refresh()
    assert panel.group_audit_button.cget("text") == "业务组审查（1）"
    panel.open_group_audit()
    finish_background(app)
    window = panel.group_window
    try:
        assert "业务组 1 组" in window.counts.get()
        assert len(window.groups.get_children()) == 1
        assert set(window.members.get_children()) == {order.file_id, invoice.file_id}
        window.members.selection_set(invoice.file_id)
        window.select_member()
        assert "成员字段详情" in window.details.get("1.0", "end")
        opened = []
        monkeypatch.setattr(panel, "open_large", lambda: opened.append(panel.files.selection()[0]))
        panel.kind_filter.set("订单截图")
        panel.refresh()
        window.members.selection_set(invoice.file_id)
        window.locate(True)
        assert opened == [invoice.file_id]
        assert panel.files.selection() == (invoice.file_id,)
        panel.open_group_audit()
        finish_background(app)
        assert panel.group_window is window
        window.search.set("no matching business")
        assert not window.groups.get_children() and not window.members.get_children()
        window.search.set("")
        assert len(window.groups.get_children()) == 1
        panel._change(lambda: __import__("standalone.review", fromlist=["unlink_groups"]).unlink_groups(panel.workspace, [order.file_id]))
        assert panel.group_audit_button.cget("text") == "业务组审查（0）"
        assert "失效／已解除 1 组" in window.counts.get()
        assert not window.groups.get_children()
        window.state.set("失效／已解除")
        window.refresh()
        assert len(window.groups.get_children()) == 1
    finally:
        window.destroy()
        panel.group_window = None


def test_group_audit_source_check_invalidates_missing_member(app, tmp_path):
    from standalone.review import create_group
    panel, order, invoice = review_workspace(app, tmp_path)
    create_group(panel.workspace, [order.file_id, invoice.file_id])
    Path(invoice.paths[0]).unlink()
    panel.open_group_audit()
    finish_background(app)
    try:
        assert not panel.workspace.groups[0].confirmed
        assert "业务组 0 组" in panel.group_window.counts.get()
        assert "失效／已解除 1 组" in panel.group_window.counts.get()
        assert not panel.workspace.document(invoice.file_id).active
    finally:
        panel.group_window.destroy()
        panel.group_window = None


def test_association_mode_dialog_saves_without_changing_group(app, tmp_path):
    from standalone.auto_link import auto_link
    panel, _, _ = review_workspace(app, tmp_path)
    auto_link(panel.workspace)
    ident = panel.workspace.groups[0].group_id
    panel.choose_association_mode()
    dialog = next(w for w in panel.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == "关联模式")
    radios = [w for w in dialog.winfo_children() if isinstance(w, gui.ttk.Radiobutton)]
    next(w for w in radios if w.cget("value") == "strict").invoke()
    next(w for w in dialog.winfo_children() if isinstance(w, gui.ttk.Button) and w.cget("text") == "保存").invoke()
    finish_background(app)
    assert panel.workspace.association_settings["mode"] == "strict"
    assert panel.workspace.groups[0].group_id == ident and panel.workspace.groups[0].confirmed


def test_confirm_all_ignores_filter_and_keeps_button_visible(app, tmp_path, monkeypatch):
    from standalone.review import load_workspace
    panel, order, invoice = review_workspace(app, tmp_path)
    panel.kind_filter.set("订单截图")
    panel.refresh()
    assert invoice.file_id not in panel.files.get_children()
    if panel.settings_visible:
        panel.toggle_settings()
    assert panel.confirm_all_button.winfo_manager() == "grid"
    stages = []
    original_update = app._update_progress
    def capture(event):
        stages.append(event["stage"])
        original_update(event)
    monkeypatch.setattr(app, "_update_progress", capture)
    panel.plan = object()
    panel.confirm_all_button.invoke()
    finish_background(app)
    assert all(d.reviewed for d in panel.workspace.documents)
    assert panel.plan is None and not panel.workspace.groups
    assert "新增确认 2" in panel.notice.get()
    assert "confirm_all" in stages and "save" in stages
    assert all(d.reviewed for d in load_workspace(Path(panel.workspace.output_root) / "复核工作区.json").documents)
    assert app.progress["value"] == 100


def test_confirm_all_save_failure_keeps_current_workspace_and_selection(app, tmp_path, monkeypatch):
    import standalone.gui as module
    panel, _, _ = review_workspace(app, tmp_path)
    original = panel.workspace.payload()
    selected = panel.files.selection()
    preview = panel.plan = object()
    errors = []
    def fail(*args, **kwargs):
        raise OSError("batch confirm save failed")
    monkeypatch.setattr(module, "save_workspace", fail)
    monkeypatch.setattr(panel, "_error", errors.append)
    panel.confirm_all()
    finish_background(app)
    assert errors and "batch confirm save failed" in str(errors[0])
    assert panel.workspace.payload() == original
    assert panel.files.selection() == selected and panel.plan is preview
    assert not (Path(panel.workspace.output_root) / "复核工作区.json").exists()


def test_confirm_all_task_mutex_and_skip_reason_display(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    order.excluded = True
    invoice.field_status["ocr"] = "OCR_FAILED"
    app.running = True
    panel.confirm_all()
    assert not any(d.reviewed for d in panel.workspace.documents)
    app.running = False
    panel.confirm_all()
    finish_background(app)
    assert "跳过 2" in panel.notice.get()
    assert "已人工排除" in panel.notice.get() and "OCR 识别失败" in panel.notice.get()
    assert not any(d.reviewed for d in panel.workspace.documents)


def test_clear_cache_button_preserves_workspace_and_table_scope(app, tmp_path):
    import sqlite3
    from test_cache_association import seed_cache
    panel, _, _ = review_workspace(app, tmp_path)
    standalone_cache = tmp_path / "standalone.sqlite3"
    table_output = tmp_path / "table"
    table_output.mkdir()
    table_cache = table_output / ".order_date_cache.sqlite3"
    for path in (standalone_cache, table_cache):
        seed_cache(path).close()
    panel.workspace.cache_path = str(standalone_cache)
    original = panel.workspace.payload()
    panel.clear_ocr_cache()
    finish_background(app)
    assert panel.workspace.payload() == original
    assert "已清除" in panel.notice.get()
    with sqlite3.connect(table_cache) as connection:
        assert connection.execute("SELECT COUNT(*) FROM ocr_jobs").fetchone()[0] == 1
    app.output_dir.set(str(table_output))
    app._clear_ocr_cache()
    finish_background(app)
    with sqlite3.connect(table_cache) as connection:
        assert connection.execute("SELECT COUNT(*) FROM ocr_jobs").fetchone()[0] == 0
    assert panel.workspace.payload() == original


def test_reassociate_saves_then_commits_and_invalidates_preview(app, tmp_path):
    from standalone.review import create_group, load_workspace
    panel, order, invoice = review_workspace(app, tmp_path)
    old = create_group(panel.workspace, [order.file_id, invoice.file_id])
    panel.workspace.rejected = [[order.file_id, invoice.file_id]]
    panel.plan = object()
    panel.reassociate_all()
    finish_background(app)
    assert panel.plan is None
    assert len(panel.workspace.groups) == 1
    assert panel.workspace.groups[0].group_id != old.group_id
    assert all(d.reviewed for d in panel.workspace.documents)
    saved = load_workspace(Path(panel.workspace.output_root) / "复核工作区.json")
    assert saved.groups[0].group_id == panel.workspace.groups[0].group_id
    assert list((Path(panel.workspace.output_root) / "关联备份").glob("*.json"))


def test_reassociate_save_failure_does_not_commit(app, tmp_path, monkeypatch):
    from standalone.review import create_group
    import standalone.gui as module
    panel, order, invoice = review_workspace(app, tmp_path)
    create_group(panel.workspace, [order.file_id, invoice.file_id])
    original = panel.workspace.payload()
    selected = panel.files.selection()
    def fail(*args, **kwargs):
        raise OSError("test save failure")
    monkeypatch.setattr(module, "save_workspace", fail)
    panel.reassociate_all()
    while app.running:
        event, payload = app.event_queue.get(timeout=10)
        if event == "progress": app._update_progress(payload)
        elif event == "error":
            assert "test save failure" in payload
            app._reset_running_state()
        elif event == "standalone_done":
            pytest.fail("Failed save must not commit")
    assert panel.workspace.payload() == original
    assert panel.files.selection() == selected
    assert list((Path(panel.workspace.output_root) / "关联备份").glob("*.json"))


def test_business_export_settings_column_selection_and_save(app,tmp_path):
    import copy
    import tkinter as tk
    from tkinter import ttk
    from standalone.review import confirm_documents
    panel,order,invoice=review_workspace(app,tmp_path)
    confirm_documents(panel.workspace,[order.file_id,invoice.file_id])
    before_review=[d.reviewed for d in panel.workspace.documents]
    panel._business_settings_dialog(copy.deepcopy(panel.workspace))
    dialog=next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    controls=list(descendants(dialog))
    columns=next(w for w in controls if isinstance(w,tk.Listbox))
    assert len(columns.curselection())==7
    columns.selection_clear(0,"end")
    columns.selection_set(0)
    columns.selection_set(4)
    uploader=next(w for w in controls if isinstance(w,ttk.Entry))
    uploader.insert(0,"测试上传人")
    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="保存设置").invoke()
    assert panel.workspace.export_settings["columns"]==["上传人","实付款"]
    assert panel.workspace.export_settings["uploader"]=="测试上传人"
    assert [d.reviewed for d in panel.workspace.documents]==before_review


def test_one_click_export_uses_background_work_and_reports_count(app,tmp_path,monkeypatch):
    from openpyxl import load_workbook
    panel,order,invoice=review_workspace(app,tmp_path)
    monkeypatch.setattr(panel,"_launch",lambda work,done:done(work()))
    panel.one_click_export()
    assert panel.latest_business_report.is_file()
    book=load_workbook(panel.latest_business_report)
    assert book.active.max_row==2
    assert len(book.active[1])==7
    assert not panel.workspace.document(order.file_id).reviewed
    assert "1 笔" in panel.notice.get()
    book.close()


def test_concrete_problem_banner_survives_loading_and_large_window(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    order.detected["order_paid_amount"] = None
    order.detected["order_paid_candidates"] = [dict(value="113.00", label="支付金额", match_method="uncertain",
        page_index=0, review_reasons=["标签未明确表示实际付款"], evidence="支付金额：113.00")]
    order.field_status["order_paid_amount"] = "NEEDS_REVIEW"
    panel.refresh()
    panel.files.selection_set(order.file_id)
    panel.show_details()
    preview = panel.source_panel
    assert "金额未明确表示已付款" in preview.problem_notice.get()
    assert "金额未明确表示已付款" in panel.files.set(order.file_id, "problem")
    assert preview.problem_label.grid_info()["row"] == 0
    assert preview.canvas.grid_info()["row"] == 4
    before = preview.problem_notice.get()
    preview.message.set("正在加载原件…")
    assert preview.problem_notice.get() == before
    assert not any(str(value).startswith("疑点｜") for value in preview.problems["values"])
    panel.open_large(preview)
    assert panel.large_panel.problem_notice.get() == before
    panel.close_large()


def test_problem_switch_updates_explicit_reason(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    order.warnings = ["未识别明确订单实付款", "交易时间标签为模糊匹配，需复核"]
    panel.show_details()
    preview = panel.source_panel
    index = next(i for i, point in enumerate(preview.points) if "交易时间标签" in point.status)
    preview.problems.current(index)
    preview.choose_problem()
    assert "交易时间标签疑似识别错字" in preview.problem_notice.get()
    assert "未识别可靠实付款" not in preview.problem_notice.get()


def test_confirm_save_failure_stays_and_rolls_back(app, tmp_path, monkeypatch):
    panel, first, second = review_workspace(app, tmp_path)
    errors = []
    monkeypatch.setattr(panel, "_error", errors.append)
    import standalone.gui as panel_module
    def fail(_):
        raise OSError("disk full")
    monkeypatch.setattr(panel_module, "save_workspace", fail)
    panel.confirm()
    finish_background(app)
    assert errors and panel.files.selection() == (first.file_id,)
    assert not panel.workspace.document(first.file_id).reviewed


def test_confirm_advances_only_after_save_and_focus_scoped_keys(app, tmp_path):
    panel, first, second = review_workspace(app, tmp_path)
    panel.confirm()
    finish_background(app)
    assert panel.files.selection() == (second.file_id,)
    assert panel.workspace.document(first.file_id).reviewed
    assert panel.files.bind("<Double-1>") and panel.files.bind("<space>")
    assert panel.source_panel.canvas.bind("<Control-Return>")
    # No root-wide hotkey which could consume spaces in a correction text box.
    assert not app.bind("<space>")
    panel.toggle_panel()
    assert str(panel.source_panel) not in panel.review_panes.panes()
    panel.toggle_panel()
    panel.toggle_large()
    assert panel.large_window.winfo_exists()
    panel.toggle_large()
    assert panel.large_window is None


def test_preview_discards_stale_results_and_clears_empty_selection(app, tmp_path):
    from PIL import Image
    panel, first, second = review_workspace(app, tmp_path)
    preview = panel.source_panel
    preview.generation += 1
    current = preview.generation
    preview.results.put((current - 1, (Image.new("RGB", (10, 10), "red"), 1, first.paths[0])))
    preview.results.put((current, (Image.new("RGB", (10, 10), "blue"), 2, first.paths[0])))
    preview.after_cancel(preview.poll_id)
    preview.poll()
    assert preview.image.getpixel((0, 0)) == (0, 0, 255) and preview.count == 2
    panel.files.selection_remove(*panel.files.selection())
    panel.show_details()
    assert preview.image is None and preview.current_path == ""


def test_preview_source_menu_uses_selected_file_without_opening_all(app, tmp_path, monkeypatch):
    panel, first, second = review_workspace(app, tmp_path)
    opened = []
    import standalone.gui as panel_module
    monkeypatch.setattr(panel_module.os, "startfile", opened.append)
    panel.open_source()
    assert opened == [Path(first.paths[0])]
    panel.copy_source_path()
    assert panel.clipboard_get() == first.paths[0]


def test_preview_background_prefers_existing_hash_match(app, tmp_path):
    import time
    from PIL import Image
    from order_date.hashing import sha256_path
    from standalone.models import Document
    panel, _, _ = review_workspace(app, tmp_path)
    valid = Path(panel.workspace.input_root) / "valid.png"
    Image.new("RGB", (80, 100), "green").save(valid)
    changed = valid.with_name("changed.png")
    Image.new("RGB", (80, 100), "red").save(changed)
    document = Document("F-preview", sha256_path(valid), [str(valid.with_name("missing.png")), str(changed), str(valid)], "order")
    panel.workspace.documents.append(document)
    panel.refresh()
    panel.files.selection_set(document.file_id)
    panel.show_details()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and panel.source_panel.image is None:
        app.update()
        time.sleep(.01)
    assert panel.source_panel.current_path == str(valid)
    assert panel.source_panel.image.getpixel((0, 0)) == (0, 128, 0)
    finish_preview(app, panel.source_panel)
    assert "暂无可靠区域定位" in panel.source_panel.message.get()


def test_preview_errors_stay_inline_and_other_records_remain_available(app, tmp_path):
    panel, first, second = review_workspace(app, tmp_path)
    preview = panel.source_panel
    preview.generation += 1
    preview.results.put((preview.generation, PermissionError("PDF encrypted / access denied")))
    preview.after_cancel(preview.poll_id)
    preview.poll()
    assert "PDF encrypted" in preview.message.get()
    assert panel.workspace.document(first.file_id).active
    panel.next_problem()
    assert panel.files.selection() == (second.file_id,)


def test_single_image_click_opens_large_but_background_and_drag_do_not(app, tmp_path, monkeypatch):
    from PIL import Image
    panel, _, _ = review_workspace(app, tmp_path)
    preview = panel.source_panel
    preview.image = Image.new("RGB", (100, 200), "white")
    preview.draw()
    finish_preview(app, preview)
    calls = []
    monkeypatch.setattr(panel, "open_large", calls.append)
    box = preview.canvas.bbox("source-image")
    x = int((box[0]+box[2])/2 - preview.canvas.canvasx(0))
    y = int((box[1]+box[3])/2 - preview.canvas.canvasy(0))
    event = SimpleNamespace(x=x, y=y)
    preview.press(event)
    preview.release(event)
    assert calls == [preview]
    blank = SimpleNamespace(x=box[2]+100, y=box[3]+100)
    preview.press(blank)
    preview.release(blank)
    assert len(calls) == 1
    preview.press(event)
    preview.drag(SimpleNamespace(x=x+30, y=y+30))
    # Returning to the press point is still a drag, not a click.
    preview.release(event)
    assert len(calls) == 1
    assert not hasattr(preview, "enlarge_button")


def test_large_reuses_window_and_preserves_source_page_and_anchor(app, tmp_path):
    from dataclasses import replace
    panel, first, _ = review_workspace(app, tmp_path)
    source = panel.source_panel
    source.page, source.count = 2, 4
    source.anchor = replace(source.anchor, page_index=2, message="page three")
    source.region = True
    panel.open_large(source)
    window = panel.large_window
    large = panel.large_panel
    assert large.large and large.fit_mode == "width"
    assert large.page == 2 and large.count == 4
    assert large.current_path == first.paths[0]
    assert large.anchor == source.anchor and large.region
    source.page = 3
    panel.open_large(source)
    assert panel.large_window is window and large.page == 3
    assert window.bind("<Escape>")
    panel.close_large()
    assert not window.winfo_exists() and panel.large_window is None


def test_large_width_fit_shows_readable_page_and_scrolls(app, tmp_path):
    from PIL import Image
    panel, _, _ = review_workspace(app, tmp_path)
    app.deiconify()
    panel.open_large()
    app.update()
    large = panel.large_panel
    large.image = Image.new("RGB", (1000, 2400), "white")
    large.draw()
    finish_preview(app, large)
    width_box = large.canvas.bbox("source-image")
    assert width_box[2]-width_box[0] >= large.canvas.winfo_width()-14
    assert width_box[3]-width_box[1] > large.canvas.winfo_height()
    large.wheel(SimpleNamespace(delta=-120))
    assert large.canvas.yview()[0] > 0
    large.fit()
    finish_preview(app, large)
    page_box = large.canvas.bbox("source-image")
    assert page_box[3]-page_box[1] <= large.canvas.winfo_height()
    large.fit_width()
    assert large.fit_mode == "width"
    panel.close_large()


def test_suggestion_selection_navigates_to_invoice_without_confirming(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    panel._proposal_column = "invoice"
    iid = panel.proposals.get_children()[0]
    revision = panel.workspace.revision
    panel.proposals.selection_set(iid)
    panel.proposals.event_generate("<<TreeviewSelect>>")
    assert panel.files.selection() == (invoice.file_id,)
    assert panel.files.focus() == invoice.file_id
    assert panel.source_panel.document.file_id == invoice.file_id
    assert "proposal_peer" in panel.files.item(order.file_id, "tags")
    assert not order.reviewed and not invoice.reviewed
    assert panel.workspace.revision == revision and not panel.workspace.groups


def test_suggestion_order_column_switches_existing_selection(app, tmp_path, monkeypatch):
    panel, order, invoice = review_workspace(app, tmp_path)
    iid = panel.proposals.get_children()[0]
    panel.proposals.selection_set(iid)
    panel._proposal_column = "invoice"
    panel.follow_proposal()
    assert panel.files.selection() == (invoice.file_id,)
    monkeypatch.setattr(panel.proposals, "identify_row", lambda y: iid)
    monkeypatch.setattr(panel.proposals, "identify_column", lambda x: "#1")
    event = SimpleNamespace(x=10, y=10)
    panel.proposal_column(event)
    panel.proposal_clicked(event)
    assert panel.files.selection() == (order.file_id,)
    assert panel.source_panel.document.file_id == order.file_id
    assert "proposal_peer" in panel.files.item(invoice.file_id, "tags")
    assert "proposal_peer" not in panel.files.item(order.file_id, "tags")


def test_suggestion_reveals_filtered_record_and_keeps_suggestion_selected(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    panel._proposal_column = "invoice"
    panel.kind_filter.set("订单截图")
    panel.state_filter.set("已确认")
    panel.search.set("not-found")
    panel.refresh()
    assert not panel.files.get_children()
    iid = panel.proposals.get_children()[0]
    panel.proposals.selection_set(iid)
    panel.follow_proposal()
    assert panel.kind_filter.get() == "全部类型" and panel.state_filter.get() == "全部状态"
    assert panel.search.get() == ""
    assert panel.files.selection() == (invoice.file_id,)
    assert panel.proposals.selection()
    assert "已清除筛选" in panel.notice.get()


def test_suggestion_keyboard_navigation_and_empty_selection_are_safe(app, tmp_path):
    panel, order, invoice = review_workspace(app, tmp_path)
    panel._proposal_column = "invoice"
    panel.proposals.selection_set(panel.proposals.get_children()[0])
    panel.follow_proposal()
    panel.proposals.selection_remove(*panel.proposals.selection())
    panel.follow_proposal()
    assert panel.files.selection() == (invoice.file_id,)


def test_grouped_evidence_columns_switch_together_and_keep_source_location(app, tmp_path):
    panel, _, invoice = review_workspace(app, tmp_path)
    invoice.detected["item_rows"] = [dict(text="PDF电阻", normalized_name="电阻 10K", source="pdf_text", page_index=1,
        bbox=[10,20,40,50], page_size=[200,300], coordinate_space="pdf_top_left", rotation=0,
        verification_status="SOURCE_CONFLICT", verification_label="来源冲突",
        verification_warnings=["型号不一致"], verification_evidence=["PDF优先"],
        comparisons=[dict(source="ocr", text="OCR电容", page_index=1, bbox=[20,30,60,70],
                          page_size=[400,600], coordinate_space="ocr_top_left", rotation=0)]),
        dict(text="PDF线材", normalized_name="线材", source="pdf_text", page_index=2,
             verification_status="SUSPICIOUS", verification_warnings=["缺少OCR对照"])]
    panel.files.selection_set(invoice.file_id)
    panel.show_details()
    preview = panel.source_panel
    assert len([point for point in preview.points if point.field == "items"]) == 2
    fields = preview.evidence_columns.fields
    assert "PDF电阻" in fields["pdf_text"].get("1.0", "end")
    assert "OCR电容" in fields["ocr"].get("1.0", "end")
    assert "型号不一致" in fields["basis"].get("1.0", "end")
    assert fields["pdf_text"].tag_ranges("different")
    assert fields["ocr"].tag_ranges("different")
    original_index = preview.problems.current()
    preview.activate_evidence("ocr")
    assert preview.problems.current() == original_index
    assert preview.anchor.source_name == "ocr" and preview.anchor.bbox == (20,30,60,70)
    preview.activate_evidence("pdf_text")
    assert preview.anchor.source_name == "pdf_text" and preview.anchor.bbox == (10,20,40,50)
    index = next(i for i, point in enumerate(preview.points) if point.original == "PDF线材")
    preview.problems.current(index)
    preview.choose_problem()
    assert "PDF线材" in fields["pdf_text"].get("1.0", "end")
    assert "OCR电容" not in fields["ocr"].get("1.0", "end")
    assert "缺少OCR对照" in fields["basis"].get("1.0", "end")
    assert preview.page == 2
    assert not invoice.reviewed and not invoice.overrides


def test_empty_document_selection_clears_all_evidence_columns(app, tmp_path):
    panel, _, _ = review_workspace(app, tmp_path)
    panel.files.selection_remove(*panel.files.selection())
    panel.show_details()
    assert all(not field.get("1.0", "end").strip() for field in panel.source_panel.evidence_columns.fields.values())


def test_sorting_evidence_and_fragment_links_preserve_review_item(app, tmp_path):
    panel, _, invoice = review_workspace(app,tmp_path)
    fragment = dict(fragment_id="P2-12",text="DEMO",bbox=[10,20,60,40],page_index=1,
        page_size=[200,300],coordinate_space="pdf_top_left",rotation=0,source="pdf_text")
    repair = dict(status="AUTO_REPAIRED",before_text="wire DEMO",candidate_text="DEMOwire",after_text="DEMOwire",
        original_order=["P2-20","P2-12"],proposed_order=["P2-12","P2-20"],fragments=[fragment],reasons=["按视觉行重排"])
    invoice.detected["item_rows"] = [dict(text="DEMOwire",normalized_name="DEMOwire",source="pdf_text",page_index=1,
        verification_status="SOURCE_CONFLICT",layout_repair=repair)]
    panel.files.selection_set(invoice.file_id)
    panel.show_details()
    preview = panel.source_panel
    fields = preview.evidence_columns.fields
    assert "修复前（旧提取）" in fields["pdf_text"].get("1.0","end")
    assert "已自动修复" in fields["basis"].get("1.0","end")
    assert "修复不等于名称核验通过" in fields["basis"].get("1.0","end")
    assert fields["basis"].tag_bind("fragment_0","<ButtonRelease-1>",None)
    index = preview.problems.current()
    preview.evidence_columns._fragment(fragment)
    assert preview.problems.current() == index and preview.page == 1
    assert preview.anchor.bbox == (10,20,60,40) and preview.anchor.source_name == "pdf_text"
    assert not invoice.reviewed and invoice.detected["item_rows"][0]["text"] == "DEMOwire"


def test_manual_edit_save_failure_keeps_original_values_and_confirmation(app,tmp_path,monkeypatch):
    from tkinter import ttk
    import standalone.gui as module
    panel, _, invoice = review_workspace(app,tmp_path)
    invoice.reviewed = True
    panel.files.selection_set(invoice.file_id)
    errors = []
    monkeypatch.setattr(panel,"_error",errors.append)
    monkeypatch.setattr(panel,"_launch",lambda work,done: done(work()))
    def fail(_):
        raise OSError("test disk full")
    monkeypatch.setattr(module,"save_workspace",fail)
    app.deiconify()
    app.update()
    panel.edit()
    dialog = next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    controls = list(descendants(dialog))
    amount = next(w for w in controls if isinstance(w,ttk.Entry) and w.get() == "113.00")
    amount.delete(0,"end")
    amount.insert(0,"114.00")
    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text") == "保存修正").invoke()
    assert errors
    unchanged = panel.workspace.document(invoice.file_id)
    assert unchanged.values["invoice_amount"] == "113.00" and unchanged.reviewed


def test_amount_edit_does_not_split_wrapped_pdf_item(app,tmp_path,monkeypatch):
    from tkinter import ttk
    panel, _, invoice = review_workspace(app,tmp_path)
    invoice.detected["items"] = ["*材料*测试线\n公对母20cm"]
    panel.files.selection_set(invoice.file_id)
    monkeypatch.setattr(panel,"_launch",lambda work,done: done(work()))
    app.deiconify()
    app.update()
    panel.edit()
    dialog = next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    controls = list(descendants(dialog))
    amount = next(w for w in controls if isinstance(w,ttk.Entry) and w.get() == "113.00")
    amount.delete(0,"end")
    amount.insert(0,"114.00")
    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text") == "保存修正").invoke()
    revised = panel.workspace.document(invoice.file_id)
    assert revised.values["invoice_amount"] == "114.00"
    assert revised.values["items"] == ["*材料*测试线\n公对母20cm"] and "items" not in revised.overrides
