import contextlib
import ctypes
import os
import queue
import sys
import threading
import traceback
from pathlib import Path
from task_progress import gui_task_context


def enable_high_dpi_awareness():
    """在创建任何窗口前启用 Windows Per-Monitor V2 DPI 感知。"""
    if sys.platform != "win32":
        return

    try:
        set_context = ctypes.windll.user32.SetProcessDpiAwarenessContext
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_bool
        if set_context(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass

    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass

    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


enable_high_dpi_awareness()

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import rename_invoices_orders as processor
from order_date.workflow import WorkflowOptions, run_order_date_workflow
from payment_info.workflow import WorkflowOptions as PaymentWorkflowOptions, run_payment_workflow
from standalone.gui import ScrollableFrame, StandalonePanel
from standalone.preferences import read_preferences, write_preferences
from order_date.model_manager import download_and_install, inspect_models
from version import __version__


class QueueWriter:
    def __init__(self, event_queue):
        self.event_queue = event_queue

    def write(self, text):
        if text:
            self.event_queue.put(("log", text))

    def flush(self):
        pass


class InvoiceAttachmentApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("报销附件整理工具")
        self.dpi = self._get_window_dpi()
        self.ui_scale = self.dpi / 96.0
        self.tk.call("tk", "scaling", self.dpi / 72.0)
        self.geometry(f"{round(1000 * self.ui_scale)}x{round(860 * self.ui_scale)}")
        self.minsize(round(760 * self.ui_scale), round(620 * self.ui_scale))

        self.csv_path = tk.StringVar()
        self.attach_root = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.name_template = tk.StringVar(value=processor.DEFAULT_NAME_TEMPLATE)
        self.dry_run = tk.BooleanVar(value=True)
        self.organize_task = tk.BooleanVar(value=True)
        self.order_date_task = tk.BooleanVar(value=False)
        self.payment_info_task = tk.BooleanVar(value=False)
        self.only_changed = tk.BooleanVar(value=True)
        self.force_recognition = tk.BooleanVar(value=False)
        self.status_text = tk.StringVar(value="请选择 CSV 和附件目录")
        self.progress_text = tk.StringVar(value="")
        self.stats_text = tk.StringVar(value="")
        self.model_status_text = tk.StringVar(value="正在检查模型…")
        self.model_source = tk.StringVar(value="自动")
        self.event_queue = queue.Queue()
        self.ocr_device = tk.StringVar(value="自动")
        self.ocr_runtime_text = tk.StringVar(value="识别设备：自动；尚未调用 OCR")
        self.running = False
        self.model_downloading = False
        self.resume_after_model_download = False

        self._configure_style()
        self._build_ui()
        self._restore_preferences()
        self._refresh_model_status()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_events)

    def _get_window_dpi(self):
        if sys.platform != "win32":
            return 96
        try:
            get_dpi = ctypes.windll.user32.GetDpiForWindow
            get_dpi.argtypes = [ctypes.c_void_p]
            get_dpi.restype = ctypes.c_uint
            return max(96, int(get_dpi(self.winfo_id())))
        except (AttributeError, OSError, ValueError):
            return 96

    def _restore_preferences(self):
        settings = read_preferences()
        device = settings.get("ocr_device", "自动")
        self.ocr_device.set(device if device in ("自动", "独显", "CPU") else "自动")
        table = settings.get("table", {})
        standalone = settings.get("standalone", {})
        if not isinstance(table, dict) or not isinstance(standalone, dict):
            return
        for key in ("csv_path", "attach_root", "output_dir", "name_template", "dry_run", "organize_task",
                    "order_date_task", "payment_info_task", "only_changed", "force_recognition"):
            variable = getattr(self, key)
            value = table.get(key)
            if isinstance(value, type(variable.get())):
                variable.set(value)
        for key in ("input_dir", "output_dir", "force"):
            variable = getattr(self.standalone_page, key)
            value = standalone.get(key)
            if isinstance(value, type(variable.get())):
                variable.set(value)
        if settings.get("active_tab") == "standalone":
            self.notebook.select(self.standalone_scroll)

    def _save_preferences(self):
        write_preferences({
            "ocr_device": self.ocr_device.get(),
            "table": {key: getattr(self, key).get() for key in
                      ("csv_path", "attach_root", "output_dir", "name_template", "dry_run", "organize_task",
                       "order_date_task", "payment_info_task", "only_changed", "force_recognition")},
            "standalone": {key: getattr(self.standalone_page, key).get() for key in ("input_dir", "output_dir", "force")},
            "active_tab": "standalone" if self.notebook.select() == str(self.standalone_scroll) else "table",
        })

    def _configure_style(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Hint.TLabel", foreground="#5f6368")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"))

    def _build_ui(self):
        container = ttk.Frame(self, padding=18)
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=4)
        container.rowconfigure(4, weight=0)

        ttk.Label(container, text="报销附件整理工具", style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            container,
            text="表格关联整理，或无需 CSV 的独立识别、核对与整理。",
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 14))

        self.notebook = ttk.Notebook(container)
        self.notebook.grid(row=2, column=0, sticky="nsew")
        self.table_page = ScrollableFrame(self.notebook)
        self.notebook.add(self.table_page, text="表格关联整理")
        self.standalone_scroll = ScrollableFrame(self.notebook)
        self.standalone_page = StandalonePanel(self.standalone_scroll.body, self)
        self.standalone_page.grid(row=0, column=0, sticky="nsew")
        self.standalone_scroll.body.rowconfigure(0, weight=1)
        self.notebook.add(self.standalone_scroll, text="独立识别整理（无需 CSV）")
        form = ttk.LabelFrame(self.table_page.body, text="输入与输出", padding=12)
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        self._add_path_row(form, 0, "CSV 数据表", self.csv_path, self._choose_csv)
        self._add_path_row(form, 1, "附件根目录", self.attach_root, self._choose_attach_root)
        self._add_path_row(form, 2, "结果保存目录", self.output_dir, self._choose_output_dir)

        ttk.Label(form, text="文件命名格式", width=13).grid(row=3, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.name_template).grid(
            row=3, column=1, sticky="ew", padx=(0, 8), pady=5
        )
        ttk.Button(form, text="说明…", command=self._show_template_help, width=9).grid(
            row=3, column=2, pady=5
        )
        ttk.Label(
            form,
            text="扩展名自动保留；建议包含 {编号} 和 {附件标记}，避免文件重名。",
            style="Hint.TLabel",
        ).grid(row=4, column=1, columnspan=2, sticky="w", pady=(0, 5))

        tasks = ttk.LabelFrame(form, text="处理任务", padding=8)
        tasks.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Checkbutton(
            tasks,
            text="整理并重命名附件",
            variable=self.organize_task,
        ).pack(anchor="w")
        ttk.Checkbutton(
            tasks,
            text="识别订单下单日期并生成 Excel",
            variable=self.order_date_task,
        ).pack(anchor="w")
        ttk.Checkbutton(
            tasks,
            text="识别支付信息并生成 Excel",
            variable=self.payment_info_task,
        ).pack(anchor="w")

        options = ttk.Frame(form)
        options.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Checkbutton(
            options,
            text="附件整理仅预演",
            variable=self.dry_run,
        ).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(
            options,
            text="OCR 仅处理新增或变化文件",
            variable=self.only_changed,
        ).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(
            options,
            text="强制重新 OCR",
            variable=self.force_recognition,
        ).pack(side="left")

        ttk.Button(options, text="清除 OCR 缓存", command=self._clear_ocr_cache).pack(side="left", padx=(12, 0))

        model_frame = ttk.LabelFrame(container, text="共享 OCR 模型", padding=8)
        model_frame.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        model_frame.columnconfigure(0, weight=1)
        ttk.Label(model_frame, textvariable=self.model_status_text).grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            model_frame,
            textvariable=self.model_source,
            values=("自动", "GitHub", "镜像"),
            state="readonly",
            width=9,
        ).grid(row=0, column=1, padx=(8, 8))
        self.model_button = ttk.Button(model_frame, text="一键获取模型", command=self._download_models)
        self.model_button.grid(row=0, column=2)
        device_row = ttk.Frame(model_frame)
        device_row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 0))
        ttk.Label(device_row, text="识别设备").pack(side="left")
        self.device_combo = ttk.Combobox(device_row, textvariable=self.ocr_device,
                                         values=("自动", "独显", "CPU"), state="readonly", width=8)
        self.device_combo.pack(side="left", padx=8)
        self.device_combo.bind("<<ComboboxSelected>>", lambda e: self._save_preferences())
        ttk.Label(device_row, textvariable=self.ocr_runtime_text).pack(side="left")

        log_frame = ttk.LabelFrame(container, text="处理日志", padding=8)
        log_frame.grid(row=4, column=0, sticky="nsew", pady=(8, 0))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            background="#fafafa",
            height=4,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")

        footer = ttk.Frame(container)
        footer.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        footer.columnconfigure(0, weight=1)

        status_area = ttk.Frame(footer)
        status_area.grid(row=0, column=0, sticky="ew")
        status_area.columnconfigure(0, weight=1)
        ttk.Label(status_area, textvariable=self.status_text).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(status_area, mode="determinate", maximum=100, length=220)
        self.progress.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.progress.grid_remove()
        ttk.Label(footer, textvariable=self.progress_text, style="Hint.TLabel").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        ttk.Label(footer, textvariable=self.stats_text, style="Hint.TLabel").grid(
            row=2, column=0, sticky="w", pady=(2, 0)
        )

        buttons = ttk.Frame(footer)
        buttons.grid(row=3, column=0, sticky="e", pady=(10, 0))
        self.clear_button = ttk.Button(buttons, text="清空日志", command=self._clear_log)
        self.clear_button.pack(side="left", padx=(0, 8))
        self.start_button = ttk.Button(
            buttons,
            text="开始处理",
            command=self._start_processing,
            style="Primary.TButton",
        )
        self.start_button.pack(side="left")

    def _add_path_row(self, parent, row, label, variable, command):
        ttk.Label(parent, text=label, width=13).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", padx=(0, 8), pady=5
        )
        ttk.Button(parent, text="浏览…", command=command, width=9).grid(
            row=row, column=2, pady=5
        )

    def _choose_csv(self):
        selected = filedialog.askopenfilename(
            parent=self,
            title="选择报销数据 CSV",
            filetypes=(("CSV 文件", "*.csv"), ("所有文件", "*.*")),
        )
        if not selected:
            return

        csv_path = Path(selected)
        self.csv_path.set(str(csv_path))
        self.output_dir.set(str(csv_path.parent / "重命名结果"))

        guessed_attach_root = csv_path.parent / f"{csv_path.stem}_附件"
        if guessed_attach_root.is_dir():
            self.attach_root.set(str(guessed_attach_root))

    def _choose_attach_root(self):
        selected = filedialog.askdirectory(parent=self, title="选择附件根目录")
        if selected:
            self.attach_root.set(selected)

    def _choose_output_dir(self):
        selected = filedialog.askdirectory(parent=self, title="选择结果保存目录")
        if selected:
            self.output_dir.set(selected)

    def _show_template_help(self):
        messagebox.showinfo(
            "命名格式说明",
            "可用占位符：\n\n"
            "{编号}  {上传人}  {用途}  {金额}\n"
            "{附件标记}  {附件类型}  {序号}  {总数}\n\n"
            "示例：\n"
            "{上传人}_{用途}_{金额}_{编号}_{附件标记}\n\n"
            "文件扩展名会自动保留，不需要写入格式。",
            parent=self,
        )

    def _validate_inputs(self):
        csv_path = Path(self.csv_path.get().strip())
        attach_root = Path(self.attach_root.get().strip())

        if not self.csv_path.get().strip() or not csv_path.is_file():
            raise ValueError("请选择存在的 CSV 数据表。")
        if not self.attach_root.get().strip() or not attach_root.is_dir():
            raise ValueError("请选择存在的附件根目录。")
        if not any((self.organize_task.get(), self.order_date_task.get(), self.payment_info_task.get())):
            raise ValueError("请至少选择一个处理任务。")
        if self.organize_task.get() and not (attach_root / "发票").is_dir():
            raise ValueError("附件根目录中缺少“发票”子目录。")
        if (self.organize_task.get() or self.order_date_task.get()) and not (attach_root / "订单截图").is_dir():
            raise ValueError("附件根目录中缺少“订单截图”子目录。")

        output_text = self.output_dir.get().strip()
        output_dir = Path(output_text) if output_text else csv_path.parent / "重命名结果"
        self.output_dir.set(str(output_dir))
        name_template = self.name_template.get()
        if self.organize_task.get():
            try:
                name_template = processor.validate_name_template(name_template)
            except ValueError as error:
                raise ValueError(str(error)) from error
            self.name_template.set(name_template)
        return csv_path, attach_root, output_dir, name_template

    def _refresh_model_status(self):
        status = inspect_models()
        self.model_status_text.set("模型已就绪" if status.ready else "模型未安装或校验失败")
        return status

    def _download_models(self, resume_processing=False):
        if self.running or self.model_downloading:
            return
        source = {"自动": "auto", "GitHub": "github", "镜像": "mirror"}[self.model_source.get()]
        self.model_downloading = True
        self.resume_after_model_download = bool(resume_processing)
        self.start_button.configure(state="disabled")
        self.model_button.configure(state="disabled")
        self.progress.grid()
        self.progress["value"] = 0
        self.status_text.set("正在获取 OCR 模型…")
        worker = threading.Thread(target=self._run_model_download, args=(source,), daemon=True)
        self._begin_task("下载OCR模型",("model_download","model_done"))
        worker.start()

    @gui_task_context
    def _run_model_download(self, source):
        try:
            status = download_and_install(
                source=source,
                progress=self._publish_progress,
            )
            self.event_queue.put(("model_done", status))
        except BaseException as error:
            self.event_queue.put(("log", traceback.format_exc()))
            self.event_queue.put(("model_error", str(error) or error.__class__.__name__))

    def _clear_ocr_cache(self):
        if not self.standalone_page._ready(False):
            return
        output_text = self.output_dir.get().strip()
        if not output_text:
            if not self.csv_path.get().strip():
                self.status_text.set("请先选择结果保存目录。")
                return
            output = Path(self.csv_path.get()).parent / "重命名结果"
        else:
            output = Path(output_text)
        self.standalone_page.clear_ocr_cache([output / ".order_date_cache.sqlite3", output / ".invoice_issuer_cache.sqlite3"])

    def _start_processing(self):
        if self.running or self.model_downloading:
            return
        if self.notebook.select() == str(self.standalone_scroll):
            self.standalone_page.start_scan()
            return

        try:
            csv_path, attach_root, output_dir, name_template = self._validate_inputs()
        except ValueError as error:
            messagebox.showerror("输入有误", str(error), parent=self)
            return

        if self.order_date_task.get() or self.payment_info_task.get():
            model_status = self._refresh_model_status()
            if not model_status.ready:
                confirmed = messagebox.askyesno(
                    "需要 OCR 模型",
                    "识别任务需要先获取 OCR 模型。是否现在下载？",
                    parent=self,
                )
                if confirmed:
                    self._download_models(resume_processing=True)
                return

        if self.organize_task.get() and not self.dry_run.get():
            extra = "，并生成识别 Excel 报告" if self.order_date_task.get() or self.payment_info_task.get() else ""
            confirmed = messagebox.askyesno(
                "确认正式处理",
                f"程序将复制并重命名附件，同时生成 summary.csv{extra}。是否继续？",
                parent=self,
            )
            if not confirmed:
                return

        self._clear_log()
        self.running = True
        self.start_button.configure(state="disabled")
        self.clear_button.configure(state="disabled")
        self.progress.grid()
        self.progress["value"] = 0
        self.progress_text.set("")
        self.stats_text.set("")
        self._begin_task("表格关联整理",("scan","copy","model_init","ocr","rules","excel","save"))
        self.status_text.set("正在处理…")

        worker = threading.Thread(
            target=self._run_worker,
            args=(
                csv_path,
                attach_root,
                output_dir,
                name_template,
                self.dry_run.get(),
                self.organize_task.get(),
                self.order_date_task.get(),
                self.only_changed.get(),
                self.force_recognition.get(),
                self.payment_info_task.get(),
            ),
            daemon=True,
        )
        worker.start()

    @gui_task_context
    def _run_worker(
        self,
        csv_path,
        attach_root,
        output_dir,
        name_template,
        dry_run,
        organize_task,
        order_date_task,
        only_changed,
        force_recognition,
        payment_info_task=False,
    ):
        writer = QueueWriter(self.event_queue)
        try:
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                if organize_task:
                    arguments = [
                        "--csv", str(csv_path),
                        "--attach-root", str(attach_root),
                        "--output-dir", str(output_dir),
                        "--name-template", name_template,
                    ]
                    if dry_run:
                        arguments.append("--dry-run")
                    processor.main(arguments)
                report_path = None
                report_paths = []
                if order_date_task:
                    result = run_order_date_workflow(
                        WorkflowOptions(
                            csv_path=csv_path,
                            attach_root=attach_root,
                            output_dir=output_dir,
                            cache_path=output_dir / ".order_date_cache.sqlite3",
                            force_reprocess=force_recognition or not only_changed,
                        ),
                        self._publish_progress,
                    )
                    report_path = result.report_path
                    report_paths.append(report_path)
                    print(f"订单日期报告已生成: {report_path}")
                if payment_info_task:
                    result = run_payment_workflow(
                        PaymentWorkflowOptions(
                            csv_path=csv_path,
                            attach_root=attach_root,
                            output_dir=output_dir,
                            cache_path=output_dir / ".order_date_cache.sqlite3",
                            force_reprocess=force_recognition or not only_changed,
                        ),
                        self._publish_progress,
                    )
                    report_path = result.report_path
                    report_paths.append(report_path)
                    print(f"支付信息报告已生成: {report_path}")
            self.event_queue.put(
                (
                    "done",
                    {"dry_run": dry_run, "organized": organize_task, "report_path": report_path,
                     "report_paths": report_paths},
                )
            )
        except BaseException as error:
            self.event_queue.put(("log", traceback.format_exc()))
            self.event_queue.put(("error", str(error) or error.__class__.__name__))

    def _publish_progress(self,payload):
        from task_progress import emit_progress
        emit_progress(callback=lambda event:self.event_queue.put(("progress",event)),**payload)

    def _poll_events(self):
        try:
            while True:
                event, payload = self.event_queue.get_nowait()
                if event == "log":
                    self._append_log(payload)
                elif event == "progress":
                    self._update_progress(payload)
                elif event == "done":
                    self._finish_success(payload)
                elif event == "error":
                    self._finish_error(payload)
                elif event == "model_done":
                    self._finish_model_download(payload)
                elif event == "model_error":
                    self._finish_model_error(payload)
                elif event == "standalone_done":
                    self.standalone_page.finish(payload)
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def _append_log(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _reset_running_state(self):
        if hasattr(self, "device_combo"):
            self.device_combo.configure(state="readonly")
        self.running = False
        reporter = getattr(self,"active_progress",None)
        if reporter and getattr(self,"_progress_result",None) != "failed":
            self._update_progress(dict(task_id=reporter.task_id,task_name=reporter.name,stage="complete",finished=True,overall=100))
        self.active_progress = None
        self._release_task_gc()
        self.start_button.configure(state="normal")
        self.clear_button.configure(state="normal")

    def _update_progress(self, payload):
        import time
        from task_progress import LABELS
        active = getattr(self,"active_progress",None)
        if payload.get("task_id"):
            if not active or payload["task_id"] != active.task_id:
                return
        elif active:
            payload = active.event(payload,deliver=False)
        if hasattr(self, "ocr_runtime_text"):
            if payload.get("actual_device"):
                device = payload["actual_device"]
                self._actual_ocr_device = "CPU" if device == "cpu" else "RTX 4060 独显" if "RTX 4060" in device else device
            if payload.get("stage") == "ocr" and payload.get("total"):
                self._ocr_batch_current, self._ocr_batch_total = payload.get("current", 0), payload["total"]
                if payload.get("current_file") and payload["current_file"] != getattr(self, "_ocr_current_file", None):
                    self._ocr_current_file = payload["current_file"]
                    self._ocr_page = 0
            for key in ("cache_hits", "new_ocr", "page"):
                if key in payload:
                    setattr(self, "_ocr_" + key, payload[key])
            self.ocr_runtime_text.set(
                f"实际设备：{getattr(self, '_actual_ocr_device', '尚未调用')}  "
                f"缓存 {getattr(self, '_ocr_cache_hits', 0)} · 新识别 {getattr(self, '_ocr_new_ocr', 0)}"
                + (f" · 附件 {self._ocr_batch_current}/{self._ocr_batch_total}" if getattr(self, '_ocr_batch_total', 0) else "")
                + (f" · 第 {self._ocr_page} 页" if getattr(self, '_ocr_page', 0) else ""))
            if payload.get("fallback_reason"):
                self._append_log("OCR 设备/重试：" + payload["fallback_reason"] + "\n")
            if "page_seconds" in payload or "inference_seconds" in payload:
                self._append_log(f"OCR 耗时 {payload.get('current_file', '')}："
                                 f"{payload.get('page_seconds', payload.get('inference_seconds', 0)):.2f} 秒\n")
            if "initialization_seconds" in payload:
                self._append_log(f"OCR 模型初始化：{payload['initialization_seconds']:.2f} 秒\n")
        if active:
            self.progress.grid()
            elapsed = int(payload.get("elapsed",time.monotonic()-active.started))
            self._progress_elapsed = elapsed
            self._progress_result = "failed" if payload.get("stage")=="failed" else "complete" if payload.get("finished") else None
            if payload.get("indeterminate") and not payload.get("finished"):
                if str(self.progress["mode"]) != "indeterminate":
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(50)
            else:
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self.progress["value"] = max(getattr(self,"_overall_progress",0),payload.get("overall",0))
                self._overall_progress = self.progress["value"]
            label = "处理失败" if self._progress_result=="failed" else "已完成" if payload.get("finished") else LABELS.get(payload.get("stage"),payload.get("stage","处理中"))
            self.status_text.set(f"{active.name}：{label}")
            current,total=payload.get("current",0),payload.get("total",0)
            file=str(payload.get("current_file", ""))
            if file:
                file=Path(file).name
            self._progress_detail = (f"{current}/{total}  " if total else "") + file
            self.progress_text.set(f"{self._progress_detail}  已用 {elapsed} 秒")
            if "accepted" in payload or "review" in payload:
                self.stats_text.set(f"自动通过 {payload.get('accepted',0)} ｜ 待复核 {payload.get('review',0)} ｜ 失败 {payload.get('failed',0)}")
            elif isinstance(payload.get("failed"),int) and not isinstance(payload.get("failed"),bool):
                self.stats_text.set(f"失败 {payload['failed']} 项")
            return
        stage_labels = {
            "scan": "扫描",
            "ocr": "缓存/OCR",
            "rules": "字段提取",
            "excel": "Excel 报告",
            "copy": "复制整理",
            "model_download": "下载模型",
            "model_done": "安装模型",
        }
        stage = str(payload.get("stage", ""))
        current = int(payload.get("current", 0) or 0)
        total = int(payload.get("total", 0) or 0)
        current_file = str(payload.get("current_file", "") or "")
        self.progress["value"] = current / total * 100 if total else 0
        label = stage_labels.get(stage, stage)
        self.status_text.set(f"当前阶段：{label}")
        self.progress_text.set(f"{current}/{total}  {current_file}" if total else current_file)
        if any(key in payload for key in ("accepted", "review", "failed")):
            self.stats_text.set(
                f"自动通过 {payload.get('accepted', 0)} ｜ 待复核 {payload.get('review', 0)} ｜ 失败 {payload.get('failed', 0)}"
            )

    def _begin_task(self,name,stages):
        self.task_device = self.ocr_device.get() if hasattr(self, "ocr_device") else "auto"
        if hasattr(self, "device_combo"):
            self.device_combo.configure(state="disabled")
        self._actual_ocr_device = "尚未调用"
        self._ocr_cache_hits = self._ocr_new_ocr = self._ocr_page = 0
        self._ocr_batch_current = self._ocr_batch_total = 0
        self._ocr_current_file = None
        from task_progress import TaskProgress
        # Tk Variable destructors must run on the UI thread. Background OCR and
        # report allocations must not collect closed dialog reference cycles.
        import gc
        if not getattr(self,"_task_gc_guard",False):
            gc.collect()
            self._task_gc_restore=gc.isenabled()
            gc.disable()
            self._task_gc_guard=True
        reporter=TaskProgress(lambda event:self.event_queue.put(("progress",event)),name,stages)
        self.active_progress=reporter
        self._overall_progress=0
        self._progress_result=None
        self._progress_detail=""
        self.stats_text.set("")
        self.progress.stop()
        self.progress.configure(mode="determinate",value=0)
        self.progress.grid()
        self._update_progress(dict(task_id=reporter.task_id,task_name=name,stage=stages[0],current=0,total=0,indeterminate=True))
        self._tick_task(reporter.task_id)
        return reporter

    def _release_task_gc(self):
        if getattr(self,"_task_gc_guard",False):
            import gc
            self._task_gc_guard=False
            if self._task_gc_restore:
                gc.enable()
            gc.collect()

    def _tick_task(self,task_id):
        import time
        active=getattr(self,"active_progress",None)
        if not active or active.task_id!=task_id or getattr(self,"_progress_result",None):
            return
        self.progress_text.set(f"{getattr(self,'_progress_detail','')}  已用 {int(time.monotonic()-active.started)} 秒")
        self.after(500,lambda:self._tick_task(task_id))

    def _finish_model_download(self, status):
        self.device_combo.configure(state="readonly")
        resume = self.resume_after_model_download
        self.model_downloading = False
        self.resume_after_model_download = False
        active=getattr(self,"active_progress",None)
        if active:
            self._update_progress(dict(task_id=active.task_id,stage="complete",finished=True,overall=100))
            self.active_progress=None
        self._release_task_gc()
        self.start_button.configure(state="normal")
        self.model_button.configure(state="normal")
        self.model_status_text.set("模型已就绪")
        self.status_text.set(status.message)
        if resume:
            self.after(100, self._start_processing)
        else:
            messagebox.showinfo("模型安装完成", status.message, parent=self)

    def _finish_model_error(self, message):
        self.device_combo.configure(state="readonly")
        self.model_downloading = False
        self.resume_after_model_download = False
        active=getattr(self,"active_progress",None)
        if active:
            self._update_progress(dict(task_id=active.task_id,stage="failed",finished=True,overall=self._overall_progress))
            self.active_progress=None
        self._release_task_gc()
        self.start_button.configure(state="normal")
        self.model_button.configure(state="normal")
        self._refresh_model_status()
        self.status_text.set("模型下载失败，请查看日志")
        messagebox.showerror("模型下载失败", message, parent=self)

    def _finish_success(self, payload):
        self._reset_running_state()
        dry_run = payload["dry_run"]
        report_path = payload.get("report_path")
        if report_path:
            self.status_text.set("处理完成，识别报告已生成")
            should_open = messagebox.askyesno(
                "处理完成",
                "识别报告已经生成：\n" + "\n".join(str(p) for p in payload.get("report_paths", [report_path])) + "\n\n是否立即打开？",
                parent=self,
            )
            if should_open:
                try:
                    for path in payload.get("report_paths", [report_path]):
                        os.startfile(path)
                except OSError as error:
                    messagebox.showerror("无法打开报告", str(error), parent=self)
        elif dry_run:
            self.status_text.set("预演完成，没有复制文件")
            messagebox.showinfo("预演完成", "请检查日志；本次没有复制文件。", parent=self)
        else:
            self.status_text.set("处理完成")
            messagebox.showinfo("处理完成", "附件和汇总表已经生成。", parent=self)

    def _finish_error(self, message):
        active=getattr(self,"active_progress",None)
        if active:
            self._update_progress(dict(task_id=active.task_id,stage="failed",finished=True,overall=getattr(self,"_overall_progress",0)))
        self._reset_running_state()
        self.status_text.set("处理失败，请查看日志")
        messagebox.showerror("处理失败", message, parent=self)

    def _on_close(self):
        if self.running or self.model_downloading:
            messagebox.showwarning("正在处理", "请等待当前处理完成后再关闭。", parent=self)
            return
        try:
            self._save_preferences()
        except OSError as error:
            self._append_log(f"界面选项未能保存：{error}\n")
        self.destroy()


def _configure_console():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="backslashreplace")


def main():
    _configure_console()
    if "--version" in sys.argv[1:]:
        print(__version__)
        return
    if "--model-status" in sys.argv[1:]:
        status = inspect_models()
        print(f"{'READY' if status.ready else 'NOT_READY'}: {status.message}")
        raise SystemExit(0 if status.ready else 1)
    app = InvoiceAttachmentApp()
    app.mainloop()


if __name__ == "__main__":
    main()
