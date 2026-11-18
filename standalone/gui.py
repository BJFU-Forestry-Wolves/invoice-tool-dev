from __future__ import annotations

import json
import os
import threading
import traceback
import copy
import subprocess
from dataclasses import asdict
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .exporter import build_plan, execute_plan, export_reports
from .models import KINDS
from .review import (confirm_documents, create_group, document_issues, edit_document, group_summary,
                     load_workspace, reject_suggestion, save_workspace, set_excluded, suggestions, unlink_groups)
from .workflow import StandaloneOptions, reclassify, run_standalone, validate_roots


class ScrollableFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        canvas = tk.Canvas(self, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.body = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.columnconfigure(0, weight=1)
        def resize(_=None):
            width = canvas.winfo_width()
            height = max(self.body.winfo_reqheight(), canvas.winfo_height())
            if (int(float(canvas.itemcget(window, "width"))), int(float(canvas.itemcget(window, "height")))) != (width, height):
                canvas.itemconfigure(window, width=width, height=height)
            bounds = canvas.bbox("all")
            if bounds is not None and tuple(map(int, canvas.tk.splitlist(canvas.cget("scrollregion")))) != bounds:
                canvas.configure(scrollregion=bounds)
        self.body.bind("<Configure>", resize)
        canvas.bind("<Configure>", resize)
        self.canvas = canvas
        self.refresh_layout = resize


class StandalonePanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.workspace = None
        self.group_window = None
        self.plan = None
        self.input_dir = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.force = tk.BooleanVar(value=False)
        self.kind_filter = tk.StringVar(value="全部类型")
        self.state_filter = tk.StringVar(value="全部状态")
        self.search = tk.StringVar()
        self.notice = tk.StringVar(value="选择混合目录后开始识别，无需CSV；匹配建议须人工确认。")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(6, weight=1)
        paths = ttk.Frame(self)
        paths.grid(row=0, column=0, sticky="ew")
        paths.columnconfigure(1, weight=1)
        for row, label, variable, command in ((0, "混合文件目录", self.input_dir, self.choose_input),
                                                (1, "结果保存目录", self.output_dir, self.choose_output)):
            ttk.Label(paths, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
            ttk.Entry(paths, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=3)
            ttk.Button(paths, text="浏览…", command=command, width=8).grid(row=row, column=2, padx=(8, 0))
        actions = ttk.Frame(self)
        actions.grid(row=1, column=0, sticky="w", pady=4)
        for label, command in (("扫描识别", self.start_scan), ("打开工作区", self.open_workspace),
                               ("保存进度", self.save), ("导出报告", self.report), ("整理预览", self.preview)):
            ttk.Button(actions, text=label, command=command, width=10).pack(side="left", padx=(0, 4))
        ttk.Checkbutton(actions, text="强制OCR", variable=self.force).pack(side="left")
        tools = ttk.Frame(self)
        tools.grid(row=2, column=0, sticky="w", pady=4)
        for label, command in (("修正所选", self.edit), ("确认所选", self.confirm), ("建立业务组", self.group),
                               ("解除关联", self.unlink), ("排除/恢复", self.exclude), ("打开原文件", self.open_source)):
            ttk.Button(tools, text=label, command=command, width=10).pack(side="left", padx=(0, 4))
        dictionary_tools = ttk.Frame(self)
        dictionary_tools.grid(row=3, column=0, sticky="w", pady=3)
        for label, command in (("采用规范名称", self.accept_names), ("导入词典", self.import_lexicon), ("导出词典", self.export_lexicon), ("重识商品区域", self.recheck_region)):
            ttk.Button(dictionary_tools, text=label, command=command, width=13).pack(side="left", padx=(0, 4))
        filters = ttk.Frame(self)
        filters.grid(row=4, column=0, sticky="ew", pady=3)
        for variable, values in ((self.kind_filter, ["全部类型", *KINDS.values()]),
                                  (self.state_filter, ["全部状态", "待复核", "已确认", "异常", "重复", "已排除", "来源失效"])):
            combo = ttk.Combobox(filters, textvariable=variable, values=values, state="readonly", width=13)
            combo.pack(side="left", padx=(0, 6))
            combo.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        ttk.Label(filters, text="搜索").pack(side="left")
        ttk.Entry(filters, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.settings_widgets = (paths, actions, tools, dictionary_tools)
        self.settings_visible = True
        self.review_started = False
        ttk.Button(filters, text="查看原件", command=self.toggle_large, width=9).pack(side="left", padx=4)
        ttk.Button(filters, text="输入/工具", command=self.toggle_settings, width=9).pack(side="left")
        more = ttk.Menubutton(filters, text="任务 ▾", width=7)
        more.pack(side="left", padx=4)
        task_menu = tk.Menu(more, tearoff=False)
        for label, command in (("扫描识别", self.start_scan), ("打开工作区", self.open_workspace),
                               ("保存进度", self.save), ("导出报告", self.report), ("整理预览", self.preview),
                               ("修正所选", self.edit), ("确认所选", self.confirm), ("建立业务组", self.group),
                               ("解除关联", self.unlink), ("排除/恢复", self.exclude), ("展开/折叠核对", self.toggle_panel)):
            task_menu.add_command(label=label, command=command)
        more.configure(menu=task_menu)
        task_menu.add_command(label="一键确认全部", command=self.confirm_all)
        task_menu.add_command(label="业务组审查", command=self.open_group_audit)
        task_menu.add_command(label="关联模式设置", command=self.choose_association_mode)
        task_menu.add_command(label="清除 OCR 缓存", command=self.clear_ocr_cache)
        task_menu.add_command(label="全部重新关联", command=self.reassociate_all)
        ttk.Button(actions, text="清除 OCR 缓存", command=self.clear_ocr_cache).pack(side="left", padx=4)
        ttk.Button(tools, text="全部重新关联", command=self.reassociate_all).pack(side="left", padx=4)
        for label, command in (("自动确定关联", self.automatic_associate), ("报销表设置与预览", self.business_settings),
                               ("导出简洁报销表", self.business_report), ("自动关联并一键导出", self.one_click_export),
                               ("打开最新报销表", self.open_latest_business_report)):
            task_menu.add_command(label=label, command=command)
        ttk.Button(filters, text="一键导出", command=self.one_click_export, width=9).pack(side="left", padx=4)
        self.latest_business_report = None
        self.search.trace_add("write", lambda *_: self.refresh())
        notice_bar = ttk.Frame(self)
        notice_bar.grid(row=5, column=0, sticky="ew", pady=3)
        notice_bar.columnconfigure(0, weight=1)
        notice_label = ttk.Label(notice_bar, textvariable=self.notice, wraplength=700)
        notice_label.grid(row=0, column=0, sticky="w")
        review_actions = ttk.Frame(notice_bar)
        review_actions.grid(row=0, column=1, sticky="ne", padx=(8, 0))
        self.confirm_all_button = ttk.Button(review_actions, text="一键确认全部", command=self.confirm_all)
        self.confirm_all_button.grid(row=0, column=0, sticky="ew")
        self.group_audit_button = ttk.Button(review_actions, text="业务组审查（0）", command=self.open_group_audit)
        self.group_audit_button.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        def wrap_notice(event):
            width = max(150, event.width - review_actions.winfo_reqwidth() - 12)
            if int(notice_label.cget("wraplength")) != width:
                notice_label.configure(wraplength=width)
        notice_bar.bind("<Configure>", wrap_notice)
        self.review_panes = ttk.Panedwindow(self, orient="horizontal")
        self.review_panes.grid(row=6, column=0, sticky="nsew")
        self._initial_sash = False
        def place_sash(event):
            if not self._initial_sash and event.width > 450:
                self._initial_sash = True
                self.review_panes.sashpos(0, round(event.width * .55))
        self.review_panes.bind("<Configure>", place_sash)
        panes = ttk.Panedwindow(self.review_panes, orient="vertical")
        self.review_panes.add(panes, weight=3)
        files_frame = ttk.Frame(panes)
        self.files = self._tree(files_frame, ("name", "kind", "state", "problem", "time", "time_type", "paid", "amount", "content", "normalized", "verification"),
                                ("来源文件", "类型", "确认状态", "主要问题", "交易参考时间", "时间类型", "订单实付款", "发票价税合计", "票面商品原文", "规范名称", "核验状态"),
                                (200, 90, 85, 300, 145, 85, 100, 100, 190, 190, 100), height=6)
        self.files.bind("<<TreeviewSelect>>", lambda _: self.show_details())
        self.files.bind("<Double-1>", lambda _: self.edit())
        panes.add(files_frame, weight=3)
        lower = ttk.Notebook(panes)
        suggestions_frame = ttk.Frame(lower)
        self.proposals = self._tree(suggestions_frame, ("order", "invoice", "score", "reason", "state"),
                                    ("订单", "发票", "排序分", "依据与提示", "状态"), (145, 145, 65, 320, 75), height=4)
        self._proposal_column = "invoice"
        self._following_proposal = False
        self.proposals.bind("<Button-1>", self.proposal_column)
        self.proposals.bind("<<TreeviewSelect>>", self.follow_proposal)
        self.proposals.bind("<ButtonRelease-1>", self.proposal_clicked)
        proposal_buttons = ttk.Frame(suggestions_frame)
        proposal_buttons.grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Button(proposal_buttons, text="确认所选建议", command=self.accept_proposal).pack(side="left", padx=4)
        ttk.Button(proposal_buttons, text="拒绝所选建议", command=self.reject_proposal).pack(side="left", padx=4)
        ttk.Label(proposal_buttons, text="一单多票请在上方多选文件后建立业务组").pack(side="left", padx=8)
        lower.add(suggestions_frame, text="匹配建议")
        self.details = scrolledtext.ScrolledText(lower, wrap="word", height=6, state="disabled")
        lower.add(self.details, text="字段与证据")
        self.groups_text = scrolledtext.ScrolledText(lower, wrap="word", height=6, state="disabled")
        lower.add(self.groups_text, text="业务组")
        panes.add(lower, weight=2)
        from .preview_panel import PreviewPanel
        self.source_panel = PreviewPanel(self.review_panes, self)
        self.review_panes.add(self.source_panel, weight=2)
        self.preview_visible = True
        self.large_window = None
        ttk.Button(tools, text="查看原件", command=self.toggle_large).pack(side="left", padx=4)
        ttk.Button(dictionary_tools, text="展开/折叠核对", command=self.toggle_panel).pack(side="left", padx=4)
        self.files.bind("<space>", lambda _: self.toggle_large() or "break")
        self.files.bind("<Control-Return>", lambda _: self.open_source() or "break")
        self.files.bind("<Button-3>", self.source_menu)
        self.current_proposals = {}

    @staticmethod
    def _tree(parent, columns, headings, widths, height):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        tree = ttk.Treeview(parent, columns=columns, show="headings", selectmode="extended", height=height)
        for name, label, width in zip(columns, headings, widths):
            tree.heading(name, text=label)
            tree.column(name, width=width, minwidth=65, stretch=True)
        vertical = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        return tree

    def _ready(self, require_workspace=True):
        if self.app.running or self.app.model_downloading:
            self.notice.set("正在处理任务，请等待完成；可以切换分页查看。")
            return False
        if require_workspace and self.workspace is None:
            self.notice.set("请先扫描识别或打开复核工作区。")
            return False
        return True

    def _selected(self):
        selected = list(self.files.selection())
        if not selected:
            raise ValueError("请在文件列表中选择附件（Ctrl/Shift 可多选）")
        return selected

    def _error(self, error):
        messagebox.showerror("独立识别整理", str(error), parent=self)

    def _launch(self, work, done):
        if not self._ready(False):
            return
        # Dispose closed Tk dialog cycles on the UI thread before the worker
        # allocates enough objects to trigger Python's cyclic collector.
        import gc
        gc.collect()
        self.app.running = True
        self.app.start_button.configure(state="disabled")
        self.app.clear_button.configure(state="disabled")
        self.app.progress.grid()
        self.app.progress["value"] = 0
        self.app.status_text.set("独立模式处理中…")
        from task_progress import progress_context
        profiles = {
            "automatic_associate":("自动确定关联",("verify","associate","save")),
            "_run_business_export":("导出报销表",("verify","associate","supplement","plan","copy","excel","save")),
            "start_scan":("扫描识别",("scan","model_init","ocr","rules","verify","associate","excel","save")),
            "business_settings":("准备报销表设置",("supplement",)),
            "preview":("整理预览与导出",("verify","plan","copy","excel","save")),
            "report":("导出识别报告",("verify","excel","save")),
        }
        method = next((key for key in profiles if f".{key}." in work.__qualname__),None)
        name, stages = profiles.get(method,("处理任务",("verify","rules","excel","save")))
        if method=="preview" and done==self._organized:
            name,stages="整理导出",("verify","copy","excel","save")
        name=getattr(work,"progress_name",name)
        stages=getattr(work,"progress_stages",stages)
        reporter = self.app._begin_task(name,stages)
        from order_date.ocr_runtime import device_context
        task_device = getattr(self.app, "task_device", "auto")

        def worker():
            try:
                with progress_context(reporter), device_context(task_device):
                    result = work()
                reporter.finish(failed=bool(getattr(result,"task_error",None)))
                self.app.event_queue.put(("standalone_done", (done, result)))
            except Exception as error:
                reporter.finish(failed=True)
                self.app.event_queue.put(("log", traceback.format_exc()))
                self.app.event_queue.put(("error", str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def finish(self, payload):
        self.app._reset_running_state()
        done, result = payload
        done(result)

    def choose_input(self):
        if not self._ready(False):
            return
        selected = filedialog.askdirectory(parent=self, title="选择混合文件目录")
        if selected:
            self.input_dir.set(selected)
            root = Path(selected)
            self.output_dir.set(str(root.with_name(root.name + "_识别整理结果")))

    def choose_output(self):
        if not self._ready(False):
            return
        selected = filedialog.askdirectory(parent=self, title="选择结果保存目录")
        if selected:
            self.output_dir.set(selected)

    def start_scan(self):
        if not self._ready(False):
            return
        try:
            if not self.input_dir.get().strip():
                raise ValueError("请选择混合文件目录")
            root, output = validate_roots(Path(self.input_dir.get()), Path(self.output_dir.get()) if self.output_dir.get().strip() else None)
        except ValueError as error:
            self._error(error)
            return
        status = self.app._refresh_model_status()
        if not status.ready:
            self.notice.set("本地OCR模型未就绪，请使用下方“一键获取模型”，完成后再次开始识别。")
            return
        self.output_dir.set(str(output))
        options = StandaloneOptions(root, output, force_reprocess=self.force.get())

        def work():
            workspace = run_standalone(options, lambda e: self.app.event_queue.put(("progress", e)))
            report = export_reports(workspace)
            return workspace, report

        def done(result):
            self.workspace, report = result
            self.latest_business_report = None
            self.plan = None
            self.refresh()
            created = self.workspace.association_summary.get("created", 0)
            self.notice.set(f"识别完成：{len(self.workspace.documents)}份唯一文件；新增自动关联 {created} 项，人工处理已保留；报告：{report}")
            self.app.status_text.set("独立识别完成，请核对字段和匹配建议")
            self.app._append_log(f"独立识别报告：{report}\n复核进度：{Path(self.workspace.output_root) / '复核工作区.json'}\n")
        self._launch(work, done)

    def open_workspace(self):
        if not self._ready(False):
            return
        path = filedialog.askopenfilename(parent=self, title="打开复核工作区", filetypes=[("JSON工作区", "*.json")])
        if not path:
            return

        def work():
            workspace = load_workspace(Path(path))
            validate_roots(Path(workspace.input_root), Path(workspace.output_root))
            return workspace

        def done(workspace):
            self.workspace, self.plan = workspace, None
            self.latest_business_report = None
            self.input_dir.set(workspace.input_root)
            self.output_dir.set(workspace.output_root)
            self.refresh()
            self.notice.set("工作区已恢复；来源变化或缺失的附件确认已失效。")
        self._launch(work, done)

    def save(self):
        if not self._ready():
            return
        try:
            self._sync_output()
        except (OSError, ValueError) as error:
            self._error(error)
            return
        draft=copy.deepcopy(self.workspace)
        def work():
            return save_workspace(draft)
        def done(path):
            self.notice.set(f"进度已保存：{path}")
        self._launch(work,done)

    def _sync_output(self):
        _, output = validate_roots(Path(self.workspace.input_root), Path(self.output_dir.get()) if self.output_dir.get().strip() else None)
        self.output_dir.set(str(output))
        if str(output) != self.workspace.output_root:
            existing = output / "复核工作区.json"
            if existing.is_file() and load_workspace(existing, verify=False).input_root != self.workspace.input_root:
                raise ValueError("此输出目录已有其他输入目录的工作区")
            self.workspace.output_root = str(output)
            self.workspace.revision += 1
            self.plan = None

    def _change(self, action):
        if not self._ready():
            return False
        before = copy.deepcopy(self.workspace)
        from task_progress import progress_context
        reporter=self.app._begin_task("保存复核操作",("verify","save"))
        def display(event):
            self.app._update_progress(event)
            self.app.update_idletasks()
        reporter.callback=display
        try:
            with progress_context(reporter):
                action()
                self.plan = None
                save_workspace(self.workspace)
            reporter.finish()
            self.app._reset_running_state()
            self.refresh()
            self.notice.set("复核已保存；整理前请重新预览。")
            return True
        except (OSError, ValueError, StopIteration) as error:
            reporter.finish(failed=True)
            self.app._reset_running_state()
            self.workspace = before
            self._error(error)
            return False

    def confirm(self):
        current = self.files.selection()
        visible = list(self.files.get_children())
        try:
            ids=self._selected()
        except ValueError as error:
            self._error(error)
            return
        self._review_task(lambda draft:confirm_documents(draft,ids),
            lambda _:self.next_problem(current[0] if current else None,visible),"确认识别结果")

    def open_group_audit(self):
        if not self._ready():
            return
        from .review import verify_sources
        def show(_):
            from .group_audit import GroupAuditWindow
            if not self.group_window or not self.group_window.winfo_exists():
                self.group_window = GroupAuditWindow(self)
            else:
                self.group_window.refresh()
            self.group_window.deiconify()
            self.group_window.lift()
            self.notice.set("业务组审查已打开；关联确定与字段核对状态分别展示。")
        self._review_task(verify_sources, show, "校验并打开业务组审查")

    def choose_association_mode(self):
        if not self._ready():
            return
        from .auto_link import MODES, association_mode
        dialog = tk.Toplevel(self)
        dialog.title("关联模式")
        dialog.transient(self.app)
        selected = tk.StringVar(value=association_mode(self.workspace))
        for key, label in MODES.items():
            ttk.Radiobutton(dialog, text=label, variable=selected, value=key).pack(anchor="w", padx=16, pady=8)
        ttk.Label(dialog, text="金额＋日期：金额一致且开票日期不早于交易参考日期；同金额多候选需人工确认。\n严格匹配：使用原有订单号、商家或商品证据规则。\n切换仅影响后续关联，保留现有有效业务组。", wraplength=430).pack(padx=16, pady=8)
        def save():
            mode = selected.get()
            dialog.destroy()
            def action(draft):
                draft.association_settings["mode"] = mode
                draft.association_diagnostics.clear()
                draft.association_summary.clear()
                draft.revision += 1
            self._review_task(action, lambda _: self.notice.set(f"关联模式已保存：{MODES[mode]}；现有有效业务组保留。"), "保存关联模式")
        ttk.Button(dialog, text="保存", command=save).pack(pady=10)

    def confirm_all(self):
        if not self._ready():
            return
        from .review import confirm_all_documents
        def done(result):
            from collections import Counter
            counts = Counter(reason for item in result["skipped"] for reason in item["reasons"])
            message = f"全部确认已保存：新增确认 {result['confirmed']} 份，原已确认 {result['already_confirmed']} 份，跳过 {len(result['skipped'])} 份。"
            message += " 原问题及来源差异保留，未接受匹配建议。"
            if counts:
                message += "\n跳过原因：" + "；".join(f"{reason} {count} 份" for reason, count in counts.items())
            self.notice.set(message)
            self.app.status_text.set(f"一键确认完成：新增 {result['confirmed']}，已确认 {result['already_confirmed']}，跳过 {len(result['skipped'])}")
            self.app._append_log(message + "\n")
            for item in result["skipped"]:
                self.app._append_log(f"跳过 {item['file_id']} {'；'.join(item['source_files'])}：{'；'.join(item['reasons'])}\n")
            if result["confirmed"]:
                self.latest_business_report = None
        self._review_task(confirm_all_documents, done, "一键确认全部", stages=("verify", "confirm_all", "save"))

    def _review_task(self,action,on_success=None,name="保存复核操作",stages=("verify","save")):
        if not self._ready():
            return
        from types import SimpleNamespace
        draft=copy.deepcopy(self.workspace)
        def work():
            try:
                value=action(draft)
                save_workspace(draft)
                return SimpleNamespace(workspace=draft,value=value,task_error=None)
            except (OSError,ValueError,StopIteration) as error:
                return SimpleNamespace(task_error=error)
        work.progress_name=name
        work.progress_stages=stages
        def done(result):
            if result.task_error:
                self._error(result.task_error)
                return
            self.workspace=result.workspace
            self.plan=None
            self.refresh()
            self.notice.set("复核操作已保存。")
            if on_success:
                on_success(result.value)
        self._launch(work,done)

    def next_problem(self, after=None, order=None):
        if not self.workspace:
            return
        visible = list(self.files.get_children())
        order = order or visible
        current = after or (self.files.selection()[0] if self.files.selection() else None)
        start = order.index(current) + 1 if current in order else 0
        for fid in order[start:] + order[:start]:
            if fid not in visible:
                continue
            d = self.workspace.document(fid)
            if not d.reviewed and not d.excluded:
                self.files.selection_set(fid)
                self.files.focus(fid)
                self.files.see(fid)
                self.show_details()
                return
        self.notice.set("当前筛选范围内没有下一条未处理记录。")

    def toggle_panel(self):
        if self.preview_visible:
            self.review_panes.forget(self.source_panel)
        else:
            self.review_panes.add(self.source_panel, weight=2)
            self.review_panes.sashpos(0, round(self.review_panes.winfo_width() * .55))
        self.preview_visible = not self.preview_visible

    def toggle_settings(self):
        for widget in self.settings_widgets:
            widget.grid_remove() if self.settings_visible else widget.grid()
        self.settings_visible = not self.settings_visible
        self.after_idle(self.app.standalone_scroll.refresh_layout)

    def toggle_large(self):
        if self.large_window and self.large_window.winfo_exists():
            self.large_window.destroy()
            self.large_window = None
            return
        self.open_large()

    def close_large(self, _=None):
        if self.large_window and self.large_window.winfo_exists():
            self.large_window.destroy()
        self.large_window = None
        return "break"

    def open_large(self, source=None):
        if not self.workspace or not self.files.selection():
            return
        source = source or self.source_panel
        document = self.workspace.document(self.files.selection()[0])
        if source.document is None or source.document.file_id != document.file_id:
            source.show_document(document, document_issues(self.workspace, document))
        from .preview_panel import PreviewPanel
        if not self.large_window or not self.large_window.winfo_exists():
            self.large_window = tk.Toplevel(self)
            self.large_window.title("原件大图 · 滚轮滚动 · Ctrl+滚轮缩放 · Esc关闭")
            width = min(1400, round(self.winfo_screenwidth() * .9))
            height = min(1000, round(self.winfo_screenheight() * .9))
            self.large_window.geometry(f"{width}x{height}")
            self.large_window.transient(self.app)
            self.large_window.protocol("WM_DELETE_WINDOW", self.close_large)
            self.large_window.bind("<Escape>", self.close_large)
            self.large_panel = PreviewPanel(self.large_window, self, self.source_panel.renderer, large=True)
            self.large_panel.pack(fill="both", expand=True)
        self.large_panel.show_document(document, document_issues(self.workspace, document))
        self.large_panel.follow_view(source)
        self.large_window.deiconify()
        self.large_window.lift()
        self.large_panel.canvas.focus_set()

    def source_menu(self, event):
        fid = self.files.identify_row(event.y)
        if not fid:
            return
        self.files.selection_set(fid)
        self.show_details()
        menu = tk.Menu(self, tearoff=False)
        for label, command in (("打开原件", self.open_source), ("在文件夹中定位", self.locate_source),
                               ("复制路径", self.copy_source_path)):
            menu.add_command(label=label, command=command)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _source_path(self, panel=None):
        panel = panel or self.source_panel
        return Path(panel.current_path)

    def locate_source(self):
        try:
            path = self._source_path().resolve()
            if path.is_file():
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
            else:
                parent = next((p for p in path.parents if p.is_dir()), None)
                if parent:
                    os.startfile(parent)
        except OSError as error:
            self.notice.set(str(error))

    def copy_source_path(self):
        self.clipboard_clear()
        self.clipboard_append(str(self._source_path()))

    def relocate_source(self):
        if not self._ready() or not self.files.selection():
            return
        selected = filedialog.askopenfilename(parent=self, title="重新定位原件（校验内容哈希）")
        if selected:
            from .review import relocate_source
            fid = self.files.selection()[0]
            def done(same):
                self.notice.set("原件路径已更新，文件内容相同，保留原人工确认。" if same else "文件内容不同，旧确认已失效；请重新扫描。")
            self._review_task(lambda draft:relocate_source(draft,fid,Path(selected)),done,"重新定位原件")

    def source_changed(self, file_id):
        if not self.workspace or self.app.running or self.app.model_downloading:
            return
        document = self.workspace.document(file_id)
        if not document.active:
            return
        def action():
            from .review import invalidate_groups
            document.active = False
            document.reviewed = False
            document.source_recovery = {}
            document.warnings.append("原件内容已变化，请重新扫描")
            invalidate_groups(self.workspace, {file_id}, "来源变化，原确认已失效")
            self.workspace.revision += 1
        self._change(action)

    def accept_names(self):
        def action():
            for fid in self._selected():
                document = self.workspace.document(fid)
                names = document.detected.get("normalized_items", [])
                if not names:
                    raise ValueError("所选附件缺少规范名称，请先手工修正")
                edit_document(self.workspace, fid, {"normalized_items": list(names)})
        self._change(action)

    def recheck_region(self):
        if not self._ready():
            return
        try:
            file_id = self._selected()[0]
        except ValueError as error:
            self._error(error)
            return

        draft = copy.deepcopy(self.workspace)
        def work():
            from .region_ocr import recheck_item_region
            from .auto_link import auto_link
            result = recheck_item_region(draft, file_id)
            created = auto_link(draft)
            save_workspace(draft)
            return result, created

        def done(result):
            self.workspace = draft
            self.plan = None
            self.refresh()
            self.notice.set(f"商品区域已重识别，新增自动关联 {len(result[1])} 项；人工处理已保留。同一OCR重试不算独立来源。")
        work.progress_name = "局部重识别与自动关联"
        work.progress_stages = ("verify", "model_init", "ocr", "associate", "save")
        self._launch(work, done)

    def import_lexicon(self):
        if not self._ready(False):
            return
        path = filedialog.askopenfilename(parent=self, title="导入自定义商品词典", filetypes=[("JSON词典", "*.json")])
        if path:
            try:
                from payment_info.item_dictionary import import_dictionary
                import_dictionary(Path(path))
                self.plan = None
                self.notice.set("词典已导入；重新扫描可复用OCR更新字段，原人工修正保留。")
            except (OSError, ValueError) as error:
                self._error(error)

    def export_lexicon(self):
        if not self._ready(False):
            return
        path = filedialog.asksaveasfilename(parent=self, title="导出商品词典", defaultextension=".json", filetypes=[("JSON词典", "*.json")])
        if path:
            try:
                from payment_info.item_dictionary import export_dictionary
                export_dictionary(Path(path))
                self.notice.set("词典已导出，可编辑后导入自定义词条。")
            except (OSError, ValueError) as error:
                self._error(error)

    def group(self):
        try:
            ids=self._selected()
        except ValueError as error:
            self._error(error)
            return
        self._review_task(lambda draft:create_group(draft,ids),name="建立业务组")

    def unlink(self):
        self._change(lambda: unlink_groups(self.workspace, self._selected()))

    def exclude(self):
        def action():
            selected = self._selected()
            restore = all(self.workspace.document(fid).excluded for fid in selected)
            set_excluded(self.workspace, selected, not restore)
        self._change(action)

    def accept_proposal(self):
        selection=self.proposals.selection()
        if len(selection)!=1:
            self._error(ValueError("请选择一条匹配建议"))
            return
        proposal=self.current_proposals[selection[0]]
        self._review_task(lambda draft:create_group(draft,[proposal.order_id,proposal.invoice_id]),name="确认关联建议")

    def proposal_column(self, event):
        if self.proposals.identify_row(event.y):
            self._proposal_column = "order" if self.proposals.identify_column(event.x) == "#1" else "invoice"

    def proposal_clicked(self, event):
        if self.proposals.identify_row(event.y):
            self.follow_proposal()

    def follow_proposal(self, _=None):
        if self._following_proposal or not self.workspace:
            return
        selected = self.proposals.selection()
        if len(selected) != 1:
            return
        proposal = self.current_proposals.get(selected[0])
        if proposal is None:
            return
        target = proposal.order_id if self._proposal_column == "order" else proposal.invoice_id
        peer = proposal.invoice_id if self._proposal_column == "order" else proposal.order_id
        self._following_proposal = True
        try:
            cleared = not self.files.exists(target)
            if cleared:
                # Navigation must reveal the requested record instead of leaving
                # an unrelated preview visible behind a restrictive filter.
                self.kind_filter.set("全部类型")
                self.state_filter.set("全部状态")
                self.search.set("")
                self.refresh()
                for iid, candidate in self.current_proposals.items():
                    if (candidate.order_id, candidate.invoice_id) == (proposal.order_id, proposal.invoice_id):
                        self.proposals.selection_set(iid)
                        break
            if not self.files.exists(target):
                self.notice.set("该建议对应的附件当前不可用，请重新扫描。")
                return
            self.files.tag_configure("proposal_peer", background="#e7f1fb")
            for iid in self.files.get_children():
                tags = tuple(tag for tag in self.files.item(iid, "tags") if tag != "proposal_peer")
                self.files.item(iid, tags=tags + (("proposal_peer",) if iid == peer else ()))
            # Keep exactly one review target selected: confirming the current
            # document must not implicitly confirm both suggested attachments.
            self.files.selection_set(target)
            self.files.focus(target)
            self.files.see(target)
            self.show_details()
            kind = "订单" if self._proposal_column == "order" else "发票"
            self.notice.set(("已清除筛选并定位" if cleared else "已定位") + kind +
                            "；点击建议中的订单/发票列可切换核对，浅蓝色为另一份候选附件，尚未确认关联。")
        finally:
            self._following_proposal = False

    def reject_proposal(self):
        def action():
            selection = self.proposals.selection()
            if not selection:
                raise ValueError("请选择匹配建议")
            for iid in selection:
                p = self.current_proposals[iid]
                reject_suggestion(self.workspace, p.order_id, p.invoice_id)
        self._change(action)

    def open_source(self, panel=None):
        if not self.workspace or not self.files.selection():
            return
        try:
            document = self.workspace.document(self._selected()[0])
            path = self._source_path(panel)
            if not path.is_file():
                raise ValueError("来源无效，请重新扫描")
            os.startfile(path)
        except (ValueError, OSError) as error:
            self._error(error)

    def edit(self):
        if not self._ready():
            return
        try:
            selected = self._selected()
            if len(selected) != 1:
                raise ValueError("每次修正一份附件")
            document = self.workspace.document(selected[0])
        except ValueError as error:
            self._error(error)
            return
        dialog = tk.Toplevel(self)
        dialog.title("核对与修正（保留原始识别值）")
        dialog.geometry("660x640")
        dialog.transient(self.app)
        dialog.grab_set()
        scroll = ScrollableFrame(dialog)
        scroll.pack(fill="both", expand=True)
        body = scroll.body
        body.columnconfigure(1, weight=1)
        variables = {}
        displayed_lists = {}
        labels = [("kind", "文档类型"), ("transaction_reference_time", "交易参考时间"), ("transaction_time_type", "时间类型"), ("invoice_amount", "发票价税合计"),
                  ("order_paid_amount", "订单实付款"), ("invoice_number", "发票号码"),
                  ("order_numbers", "订单号（一行一个）"), ("merchant", "商家名称"), ("seller", "销售方名称"),
                  ("invoice_date", "开票日期 YYYY-MM-DD"), ("items", "商品原文（一行一项）"), ("normalized_items", "规范名称（一行一项）")]
        for row, (key, label) in enumerate(labels):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="nw", padx=8, pady=6)
            if key == "kind":
                variable = tk.StringVar(value=KINDS[document.effective_kind])
                widget = ttk.Combobox(body, textvariable=variable, values=list(KINDS.values()), state="readonly")
            elif key == "transaction_time_type":
                variable = tk.StringVar(value={"payment":"付款时间", "purchase":"订购时间"}.get(document.values.get(key), ""))
                widget = ttk.Combobox(body, textvariable=variable, values=["", "付款时间", "订购时间"], state="readonly")
            elif key in ("items", "order_numbers", "normalized_items"):
                variable = tk.Text(body, height=4, width=35, wrap="word")
                displayed_lists[key] = [" ".join(value.splitlines()) for value in document.values.get(key, [])]
                variable.insert("1.0", "\n".join(displayed_lists[key]))
                widget = variable
            else:
                variable = tk.StringVar(value=document.values.get(key) or "")
                widget = ttk.Entry(body, textvariable=variable)
            widget.grid(row=row, column=1, sticky="ew", padx=8, pady=6)
            variables[key] = variable
        ttk.Label(body, text="时间需明确类型。票面原文与规范名称分别保留；修改文档类型会复用OCR重新提取。", wraplength=570).grid(row=len(labels), column=0, columnspan=2, padx=8, pady=8)

        def apply():
            try:
                from .review import validate_edits
                changes = {key: [line.strip() for line in variable.get("1.0", "end").splitlines() if line.strip()]
                           if key in ("items", "order_numbers", "normalized_items") else variable.get().strip() for key, variable in variables.items()}
                # The editor uses one item per physical line. A wrapped PDF
                # name must not silently become two items on an unrelated edit.
                for key, displayed in displayed_lists.items():
                    if changes[key] == displayed:
                        changes[key] = list(document.values.get(key, []))
                kind_label = changes.pop("kind")
                kind = next(key for key, label in KINDS.items() if label == kind_label)
                changes["transaction_time_type"] = {"付款时间":"payment", "订购时间":"purchase", "":None}[changes["transaction_time_type"]]
                changes = validate_edits(changes)
                changed_fields = {key: value for key, value in changes.items() if value != document.values.get(key)}
                kind_changed = kind != document.effective_kind
                dialog.destroy()

                def work():
                    revised = copy.deepcopy(self.workspace)
                    if kind_changed:
                        reclassify(revised, document.file_id, kind)
                    if changed_fields:
                        edit_document(revised, document.file_id, changed_fields)
                    save_workspace(revised)
                    return revised

                def done(revised):
                    self.workspace = revised
                    self.plan = None
                    self.refresh()
                    self.notice.set("修正已保存，请核对并确认；旧业务组关联已失效。")
                self._launch(work, done)
            except (ValueError, OSError) as error:
                self._error(error)
        ttk.Button(dialog, text="保存修正", command=apply).pack(side="right", padx=12, pady=10)
        ttk.Button(dialog, text="取消", command=dialog.destroy).pack(side="right", pady=10)

    def refresh(self):
        from payment_info.review_issues import document_review_issues, issue_summary
        if self.workspace is None:
            return
        if not self.review_started:
            self.review_started = True
            if self.settings_visible:
                self.toggle_settings()
        selected = set(self.files.selection())
        self.files.delete(*self.files.get_children())
        query = self.search.get().casefold().strip()
        for d in self.workspace.documents:
            v = d.values
            state = "来源失效" if not d.active else "已排除" if d.excluded else "已确认" if d.reviewed else "待复核"
            if self.kind_filter.get() != "全部类型" and KINDS[d.effective_kind] != self.kind_filter.get():
                continue
            wanted = self.state_filter.get()
            if wanted == "重复" and len(d.paths) < 2:
                from .review import invoice_duplicates
                if not any(d in docs for docs in invoice_duplicates(self.workspace).values()):
                    continue
            elif wanted == "异常" and not document_issues(self.workspace, d):
                continue
            elif wanted not in ("全部状态", "重复", "异常") and state != wanted:
                continue
            if query and query not in (" ".join(d.paths) + json.dumps(v, ensure_ascii=False)).casefold():
                continue
            self.files.insert("", "end", iid=d.file_id, values=(Path(d.paths[0]).name + (f"（{len(d.paths)}份）" if len(d.paths) > 1 else ""),
                                                                KINDS[d.effective_kind], state, issue_summary(document_review_issues(d, document_issues(self.workspace, d))), v.get("transaction_reference_time", v.get("payment_time")) or "",
                                                                {"payment":"付款时间", "purchase":"订购时间"}.get(v.get("transaction_time_type"), ""),
                                                                v.get("order_paid_amount") or "", v.get("invoice_amount") or "", "；".join(v.get("items", [])),
                                                                "；".join(v.get("normalized_items", [])), v.get("item_verification", {}).get("label", "")))
        for fid in selected:
            if self.files.exists(fid):
                self.files.selection_add(fid)
        if not self.files.selection() and self.files.get_children():
            from .source_preview import anchors
            visible = list(self.files.get_children())
            pending = [fid for fid in visible if not self.workspace.document(fid).reviewed and not self.workspace.document(fid).excluded]
            first = min(pending or visible, key=lambda fid: min(a.priority for a in anchors(
                self.workspace.document(fid), document_issues(self.workspace, self.workspace.document(fid)))))
            self.files.selection_set(first)
        self.proposals.delete(*self.proposals.get_children())
        self.current_proposals = {}
        for index, proposal in enumerate(suggestions(self.workspace)):
            iid = str(index)
            self.current_proposals[iid] = proposal
            a, b = self.workspace.document(proposal.order_id), self.workspace.document(proposal.invoice_id)
            self.proposals.insert("", "end", iid=iid, values=(Path(a.paths[0]).name, Path(b.paths[0]).name, proposal.score,
                                                               "；".join(proposal.reasons + proposal.warnings), "已拒绝" if proposal.state == "rejected" else "待确认"))
        self._set_text(self.groups_text, json.dumps([group_summary(self.workspace, g) for g in self.workspace.groups], ensure_ascii=False, indent=2))
        valid_count = sum(group_summary(self.workspace, group)["confirmed"] for group in self.workspace.groups)
        self.group_audit_button.configure(text=f"业务组审查（{valid_count}）")
        if self.group_window and self.group_window.winfo_exists():
            self.group_window.refresh()
        self.show_details()

    @staticmethod
    def _set_text(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def show_details(self):
        if not self.workspace or not self.files.selection():
            self.source_panel.clear()
            if self.large_window and self.large_window.winfo_exists():
                self.large_panel.clear()
            return
        document = self.workspace.document(self.files.selection()[0])
        self.source_panel.show_document(document, document_issues(self.workspace, document))
        if self.large_window and self.large_window.winfo_exists():
            self.large_panel.show_document(document, document_issues(self.workspace, document))
        from .review import linked_item_checks
        from payment_info.review_issues import document_review_issues, issues_payload
        self._set_text(self.details, json.dumps({"具体问题": issues_payload(document_review_issues(document, document_issues(self.workspace, document))),
            **asdict(document), "已确认订单核验": linked_item_checks(self.workspace, document)}, ensure_ascii=False, indent=2))

    def report(self):
        if not self._ready():
            return
        try:
            self._sync_output()
        except ValueError as error:
            self._error(error)
            return

        def work():
            report = export_reports(self.workspace)
            save_workspace(self.workspace)
            return report

        def done(report):
            self.refresh()
            self.notice.set(f"报告已导出：{report}")
            self.app.status_text.set("独立识别报告已导出")
        self._launch(work, done)

    def automatic_associate(self):
        if not self._ready():
            return
        from .auto_link import auto_link
        draft = copy.deepcopy(self.workspace)
        def work():
            created = auto_link(draft)
            save_workspace(draft)
            return draft, created
        def done(result):
            self.workspace, created = result
            self.plan = None
            if created:
                self.latest_business_report = None
            self.refresh()
            self.notice.set(f"自动确定 {len(created)} 项关联；字段疑点和人工核对状态保留。")
        self._launch(work, done)

    def clear_ocr_cache(self, cache_paths=None):
        if not self._ready(False):
            return
        if cache_paths is None:
            if self.workspace is not None:
                cache_paths = [Path(self.workspace.cache_path)]
            else:
                if not self.output_dir.get().strip() and not self.input_dir.get().strip():
                    self.notice.set("请先选择输入目录、输出目录或打开工作区。")
                    return
                output = Path(self.output_dir.get()) if self.output_dir.get().strip() else Path(self.input_dir.get()).with_name(Path(self.input_dir.get()).name + "_识别整理结果")
                cache_paths = [output / ".order_date_cache.sqlite3"]
        def work():
            from order_date.cache_cleanup import clear_ocr_caches
            return clear_ocr_caches(cache_paths)
        def done(result):
            text = (f"已清除 {result['files']} 个文件的 OCR 缓存，共 {result['records']} 条记录。下次扫描将重新识别。"
                    if result["records"] else "无可清理缓存。")
            text += " 人工处理、模型及原件已保留。"
            self.notice.set(text)
            self.app.status_text.set(text)
            self.app._append_log(text + "\n")
        work.progress_name = "清除 OCR 缓存"
        work.progress_stages = ("cache_clear",)
        self._launch(work, done)

    def reassociate_all(self):
        if not self._ready():
            return
        draft = copy.deepcopy(self.workspace)
        def work():
            from .auto_link import reassociate_all
            result = reassociate_all(draft)
            save_workspace(draft)
            return result
        def done(result):
            self.workspace = draft
            self.plan = None
            self.refresh()
            remaining = result["unmatched"]
            self.latest_business_report = None
            self.notice.set(f"已重新关联 {len(result['created'])} 项；未关联订单 {remaining['order']} 份、发票 {remaining['invoice']} 份。人工字段和排除项已保留。")
            self.app._append_log(f"重新关联前备份：{result['backup']}\n")
        work.progress_name = "全部重新关联"
        work.progress_stages = ("verify", "associate", "save")
        self._launch(work, done)

    def open_latest_business_report(self):
        if self.latest_business_report and Path(self.latest_business_report).is_file():
            os.startfile(str(self.latest_business_report))
        else:
            self.notice.set("尚未生成报销表，请先导出。")

    def business_report(self):
        self._run_business_export(False)

    def one_click_export(self):
        self._run_business_export(True)

    def _run_business_export(self, organize):
        if not self._ready():
            return
        try:
            self._sync_output()
        except ValueError as error:
            self._error(error)
            return
        from .business_export import supplement_invoice_types, export_business_report, business_rows, validate_settings
        from .auto_link import auto_link
        draft = copy.deepcopy(self.workspace)
        def work():
            created = auto_link(draft) if organize else []
            supplement_invoice_types(draft)
            settings = validate_settings(draft.export_settings)
            save_workspace(draft)
            count = len(business_rows(draft))
            if organize:
                plan = build_plan(draft, unmatched_folder="未关联附件")
                report, outcomes = execute_plan(draft, plan, lambda e: self.app.event_queue.put(("progress",e)),
                                               simple=True, detailed=settings["detailed"])
            else:
                report, outcomes = export_business_report(draft), []
                if settings["detailed"]:
                    export_reports(draft, report.parent)
            return draft, report, count, created, outcomes
        def done(result):
            self.workspace, report, count, created, outcomes = result
            self.latest_business_report = report
            self.plan = None
            self.refresh()
            failures = sum(op.get("status")=="COPY_FAILED" for op in outcomes)
            self.notice.set(f"报销表已导出 {count} 笔；新增自动关联 {len(created)} 项；复制失败 {failures} 份。任务菜单可打开最新报销表。\n{report}")
            self.app.status_text.set(f"报销表已导出，共 {count} 笔")
        work.progress_name="自动关联并导出" if organize else "导出报销表"
        work.progress_stages=("verify","associate","supplement","plan","copy","excel","save") if organize else ("verify","supplement","excel","save")
        self._launch(work, done)

    def business_settings(self):
        if not self._ready():
            return
        from .business_export import supplement_invoice_types
        draft = copy.deepcopy(self.workspace)
        def work():
            supplement_invoice_types(draft)
            return draft
        self._launch(work, self._business_settings_dialog)

    def _business_settings_dialog(self, draft):
        from .business_export import ALL_COLUMNS, business_rows, validate_settings
        settings = validate_settings(draft.export_settings)
        from .exporter import workspace_token
        original_token = workspace_token(self.workspace)
        dialog = tk.Toplevel(self)
        dialog.title("报销表字段、上传人与用途")
        dialog.geometry("1040x650")
        dialog.transient(self.app)
        dialog.grab_set()
        bar = ttk.Frame(dialog, padding=8)
        bar.pack(fill="x")
        uploader = tk.StringVar(value=settings["uploader"])
        detailed = tk.BooleanVar(value=settings["detailed"])
        ttk.Label(bar,text="默认上传人").pack(side="left")
        ttk.Entry(bar,textvariable=uploader,width=20).pack(side="left",padx=5)
        ttk.Checkbutton(bar,text="另存详细识别报告",variable=detailed).pack(side="left",padx=10)
        layout_bar=ttk.Frame(dialog,padding=(8,0,8,8))
        layout_bar.pack(fill="x")
        type_options={"订单发票分开":"separate","订单发票混合":"mixed"}
        date_options={"所有附件不分日期":"none","按年月":"month","按具体日期":"day"}
        type_layout=tk.StringVar(value=next(k for k,v in type_options.items() if v==settings["type_layout"]))
        date_layout=tk.StringVar(value=next(k for k,v in date_options.items() if v==settings["date_layout"]))
        ttk.Label(layout_bar,text="附件目录").pack(side="left")
        type_combo=ttk.Combobox(layout_bar,textvariable=type_layout,values=list(type_options),state="readonly",width=20)
        type_combo.pack(side="left",padx=6)
        date_combo=ttk.Combobox(layout_bar,textvariable=date_layout,values=list(date_options),state="readonly",width=22)
        date_combo.pack(side="left",padx=6)
        panes = ttk.Panedwindow(dialog,orient="horizontal")
        panes.pack(fill="both",expand=True,padx=8)
        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left,weight=1)
        panes.add(right,weight=5)
        ttk.Label(left,text="选择导出列（可多选）").pack(anchor="w")
        columns = tk.Listbox(left,selectmode="multiple",exportselection=False,width=22,height=15)
        columns.pack(fill="both",expand=True)
        names = settings["columns"] + [c for c in ALL_COLUMNS if c not in settings["columns"]]
        for i,name in enumerate(names):
            columns.insert("end",name)
            if name in settings["columns"]:
                columns.selection_set(i)
        tools = ttk.Frame(left)
        tools.pack(fill="x")
        tree = ttk.Treeview(right,show="headings",selectmode="extended")
        tree.grid(row=0,column=0,sticky="nsew")
        right.rowconfigure(0,weight=1)
        right.columnconfigure(0,weight=1)
        scroll = ttk.Scrollbar(right,orient="horizontal",command=tree.xview)
        scroll.grid(row=1,column=0,sticky="ew")
        vertical = ttk.Scrollbar(right,orient="vertical",command=tree.yview)
        vertical.grid(row=0,column=1,sticky="ns")
        tree.configure(xscrollcommand=scroll.set,yscrollcommand=vertical.set)
        note = tk.StringVar()
        def collect():
            selected = [columns.get(i) for i in columns.curselection()]
            draft.export_settings = validate_settings(dict(columns=selected,uploader=uploader.get(),detailed=detailed.get(),
                type_layout=type_options[type_layout.get()],date_layout=date_options[date_layout.get()]))
        def refresh(*_):
            try:
                collect()
            except ValueError as error:
                note.set(str(error))
                return
            selected = list(tree.selection())
            labels = draft.export_settings["columns"]
            tree.delete(*tree.get_children())
            tree.configure(columns=[f"c{i}" for i in range(len(labels))])
            for i,label in enumerate(labels):
                tree.heading(f"c{i}",text=label)
                tree.column(f"c{i}",width=220 if label=="用途（必填）" else 130)
            rows = business_rows(draft)
            for row in rows:
                tree.insert("","end",iid=row["item_id"],values=[row["values"][c] if row["values"][c] is not None else "" for c in labels])
            for item in selected:
                if tree.exists(item): tree.selection_add(item)
            note.set(f"当前已确定 {len(rows)} 笔；一键自动关联后数量可能变化。双击修改上传人与用途，允许空用途导出。")
        def move(step):
            chosen = list(columns.curselection())
            if not chosen: return
            ordered = list(columns.get(0,"end"))
            for i in chosen if step<0 else reversed(chosen):
                j=i+step
                if 0<=j<len(ordered) and j not in chosen:
                    ordered[i],ordered[j]=ordered[j],ordered[i]
                    chosen[chosen.index(i)]=j
            columns.delete(0,"end")
            for name in ordered: columns.insert("end",name)
            for i in chosen: columns.selection_set(i)
            refresh()
        ttk.Button(tools,text="上移",command=lambda:move(-1)).pack(side="left")
        ttk.Button(tools,text="下移",command=lambda:move(1)).pack(side="left")
        purpose = tk.StringVar()
        bottom = ttk.Frame(dialog,padding=8)
        bottom.pack(fill="x")
        ttk.Label(bottom,text="批量用途").pack(side="left")
        ttk.Entry(bottom,textvariable=purpose,width=35).pack(side="left",padx=4)
        def batch():
            for key in tree.selection():
                draft.business_metadata.setdefault(key,{})["purpose"]=purpose.get()
            refresh()
        ttk.Button(bottom,text="应用到所选业务",command=batch).pack(side="left")
        def edit_row(_=None):
            if not tree.selection(): return
            key=tree.selection()[0]
            row=next(r for r in business_rows(draft) if r["item_id"]==key)
            edit=tk.Toplevel(dialog)
            edit.title("修改上传人与用途")
            edit.transient(dialog)
            edit.grab_set()
            person=tk.StringVar(value=row["values"]["上传人"])
            ttk.Label(edit,text="上传人").pack(anchor="w",padx=8)
            ttk.Entry(edit,textvariable=person,width=50).pack(padx=8,pady=4)
            text=scrolledtext.ScrolledText(edit,width=55,height=6)
            text.pack(padx=8,pady=4)
            text.insert("1.0",row["values"]["用途（必填）"] or "")
            def apply():
                draft.business_metadata[key]=dict(uploader=person.get(),purpose=text.get("1.0","end-1c"))
                edit.destroy()
                dialog.grab_set()
                refresh()
            ttk.Button(edit,text="应用",command=apply).pack(pady=8)
        tree.bind("<Double-1>",edit_row)
        ttk.Label(dialog,textvariable=note,wraplength=960).pack(anchor="w",padx=8,pady=5)
        def save():
            try:
                if workspace_token(self.workspace) != original_token:
                    raise ValueError("工作区已变化，请重新打开导出设置，避免覆盖新的复核进度")
                collect()
                draft.revision+=1
                save_workspace(draft)
            except (ValueError,OSError) as error:
                messagebox.showerror("无法保存",str(error),parent=dialog)
                return
            self.workspace=draft
            self.plan=None
            dialog.destroy()
            self.refresh()
            self.notice.set("报销表设置已保存，可使用一键导出或单独导出简洁报销表。")
        ttk.Button(bottom,text="保存设置",command=save).pack(side="right")
        ttk.Button(bottom,text="取消",command=dialog.destroy).pack(side="right",padx=5)
        columns.bind("<<ListboxSelect>>",refresh)
        type_combo.bind("<<ComboboxSelected>>",refresh)
        date_combo.bind("<<ComboboxSelected>>",refresh)
        uploader.trace_add("write",refresh)
        refresh()

    def preview(self):
        if not self._ready():
            return
        try:
            self._sync_output()
        except ValueError as error:
            self._error(error)
            return

        def work():
            plan = build_plan(self.workspace)
            save_workspace(self.workspace)
            return plan

        def done(plan):
            self.plan = plan
            self.refresh()
            dialog = tk.Toplevel(self)
            dialog.title("整理预览：原文件保留")
            dialog.geometry("800x520")
            dialog.transient(self.app)
            dialog.grab_set()
            from .business_export import validate_settings
            layout_settings=validate_settings(self.workspace.export_settings)
            layout_bar=ttk.Frame(dialog)
            layout_bar.pack(fill="x",padx=10,pady=5)
            type_values={"订单发票分开":"separate","订单发票混合":"mixed"}
            date_values={"不分日期":"none","按年月":"month","按具体日期":"day"}
            kinds=tk.StringVar(value=next(k for k,v in type_values.items() if v==layout_settings["type_layout"]))
            dates=tk.StringVar(value=next(k for k,v in date_values.items() if v==layout_settings["date_layout"]))
            ttk.Label(layout_bar,text="附件类型").pack(side="left")
            ttk.Combobox(layout_bar,textvariable=kinds,values=list(type_values),state="readonly",width=17).pack(side="left",padx=5)
            ttk.Label(layout_bar,text="日期目录").pack(side="left")
            ttk.Combobox(layout_bar,textvariable=dates,values=list(date_values),state="readonly",width=14).pack(side="left",padx=5)
            def change_layout():
                if self._change(lambda:self.workspace.export_settings.update(type_layout=type_values[kinds.get()],date_layout=date_values[dates.get()])):
                    dialog.destroy()
                    self.preview()
            ttk.Button(layout_bar,text="应用并重新预览",command=change_layout).pack(side="left")
            ttk.Label(dialog, text=f"目标批次：{plan.batch_dir}", wraplength=760).pack(anchor="w", padx=10, pady=8)
            preview = scrolledtext.ScrolledText(dialog, wrap="word")
            preview.pack(fill="both", expand=True, padx=10)
            preview.insert("end", "\n\n".join("正式序号：" + (op.sequence or "无（待复核或重复附件）") + "\n纳入依据：" + op.inclusion +
                           "\n" + "\n".join(op.source_paths) + "\n→ " + op.destination for op in plan.operations) or "没有可复制的附件")
            preview.configure(state="disabled")

            def organize():
                dialog.destroy()
                self._launch(lambda: execute_plan(self.workspace, plan, lambda e: self.app.event_queue.put(("progress", e))), self._organized)
            ttk.Button(dialog, text="整理导出（复制副本）", command=organize).pack(side="right", padx=10, pady=10)
            ttk.Button(dialog, text="取消", command=dialog.destroy).pack(side="right", pady=10)
        self._launch(work, done)

    def _organized(self, result):
        report, outcomes = result
        failed = sum(o["status"] == "COPY_FAILED" for o in outcomes)
        self.plan = None
        self.refresh()
        self.notice.set(f"整理完成：复制 {len(outcomes) - failed}，失败 {failed}。报告：{report}")
        self.app.status_text.set("独立整理完成；原文件保留，操作清单已保存")
