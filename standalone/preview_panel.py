from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import queue
import tkinter as tk
from tkinter import ttk
from order_date.hashing import sha256_path

from .source_preview import SourceReference, SourceRenderer, SourceChangedError, anchors, project_box
from .evidence_columns import EvidenceColumns, SOURCE_COLORS


class PreviewPanel(ttk.Frame):
    def __init__(self, master, owner, renderer=None, large=False):
        super().__init__(master, padding=5)
        self.owner = owner
        self.large = large
        self.fit_mode = "width" if large else "page"
        self.press_position = None
        self.dragged = False
        self.press_on_image = False
        self.renderer = renderer or SourceRenderer()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="source-preview")
        self.results = queue.Queue()
        self.generation = 0
        self.pending = None
        self.future = None
        self.document = None
        self.document_key = None
        self.image = None
        self.page = 0
        self.count = 1
        self.zoom = 1.0
        self.photo = None
        self.closed = False
        self.resize_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preview-scale")
        self.resize_future = None
        self.resize_pending = None
        self.draw_version = 0
        # Keep only the newest request outside the executor, so resizing cannot
        # build up a queue of obsolete full-resolution images.
        self.draw_request = None
        self.photo_key = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)
        self.problem_notice = tk.StringVar(value="选择记录后查看具体问题")
        self.problem_label = tk.Label(self, textvariable=self.problem_notice, anchor="w", justify="left",
                                      background="#fff4dc", foreground="#8a4b08", font=("Microsoft YaHei UI", 10, "bold"),
                                      wraplength=350, padx=8, pady=7)
        self.problem_label.grid(row=0, column=0, columnspan=2, sticky="ew")
        # Separate from the loading/page message: rendering cannot hide a problem.
        self.problem_label.bind("<Configure>", lambda e: self.wrap(self.problem_label, max(140, e.width-20)))
        self.message = tk.StringVar(value="选择记录即可核对原件")
        header = ttk.Frame(self)
        header.grid(row=1, column=0, columnspan=2, sticky="ew")
        header.columnconfigure(0, weight=1)
        message_label = ttk.Label(header, textvariable=self.message, wraplength=360)
        message_label.grid(row=0, column=0, sticky="ew")
        self.bind("<Configure>", lambda e: self.wrap(message_label, max(160, e.width-12)))
        self.source = ttk.Combobox(self, state="readonly")
        self.source.grid(row=2, column=0, sticky="ew")
        self.source.bind("<<ComboboxSelected>>", lambda _: self.load())
        self.problems = ttk.Combobox(self, state="readonly")
        self.problems.grid(row=3, column=0, sticky="ew", pady=4)
        self.problems.bind("<<ComboboxSelected>>", self.choose_problem)
        self.canvas = tk.Canvas(self, background="#e9edf1", height=230, width=330, highlightthickness=0, takefocus=True)
        self.canvas.grid(row=4, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _: self.draw(delay=80))
        self.canvas.configure(cursor="fleur" if large else "")
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Double-1>", lambda e: self.fit_width() if large else
                         owner.open_large(self) if self.hit_image(e.x, e.y) else None)
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Control-MouseWheel>", lambda e: self.scale(1.25 if e.delta > 0 else .8) or "break")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=4, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.bind("<space>", lambda _: owner.toggle_large() or "break")
        self.canvas.bind("<Control-Return>", lambda _: owner.open_source(self) or "break")
        nav = ttk.Frame(self)
        nav.grid(row=5, column=0, sticky="ew")
        for label, command in (("‹", lambda: self.turn(-1)), ("›", lambda: self.turn(1)),
                               ("适应", self.fit), ("−", lambda: self.scale(.8)), ("＋", lambda: self.scale(1.25)),
                               ("整页/疑点", self.toggle_region)):
            ttk.Button(nav, text=label, command=command, width=5).pack(side="left", fill="x", expand=True)
        self.region = False
        self.evidence_columns = EvidenceColumns(self, self.activate_evidence)
        self.evidence_columns.grid(row=6, column=0, columnspan=2, sticky="ew", pady=4)
        buttons = ttk.Frame(self)
        buttons.grid(row=7, column=0, sticky="ew")
        for label, command in (("修正", owner.edit), ("确认", owner.confirm), ("下一个问题", owner.next_problem),
                               ("重新定位", owner.relocate_source)):
            ttk.Button(buttons, text=label, command=command, width=9).pack(side="left")
        self.poll_id = self.after(60, self.poll)
        self.bind("<Destroy>", self.cleanup)

    def press(self, event):
        self.canvas.focus_set()
        self.press_position = (event.x, event.y)
        self.press_on_image = self.hit_image(event.x, event.y)
        self.dragged = False
        self.canvas.scan_mark(event.x, event.y)

    def hit_image(self, x, y):
        box = self.canvas.bbox("source-image")
        if self.image is None or box is None:
            return False
        cx, cy = self.canvas.canvasx(x), self.canvas.canvasy(y)
        return box[0] <= cx < box[2] and box[1] <= cy < box[3]

    def hover(self, event):
        if not self.large:
            self.canvas.configure(cursor="hand2" if self.hit_image(event.x, event.y) else "")

    def drag(self, event):
        if self.press_position:
            x, y = self.press_position
            if abs(event.x-x) >= 5 or abs(event.y-y) >= 5:
                self.dragged = True
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def release(self, event):
        if self.press_position and self.press_on_image and not self.dragged and not self.large:
            x, y = self.press_position
            if abs(event.x-x) < 5 and abs(event.y-y) < 5 and self.hit_image(event.x, event.y):
                self.owner.open_large(self)
        self.press_position = None

    def follow_view(self, source):
        """Copy the displayed source/page/anchor, never the recognition values."""
        self.points = list(source.points)
        self.problems.configure(values=source.problems.cget("values"))
        self.problems.current(max(0, source.problems.current()))
        self.anchor = source.anchor
        self.page, self.count = source.page, source.count
        self.source.set(source.current_path)
        self.auto_source = False
        self.region = source.region
        self.fit_mode = "width"
        self.zoom = 1
        self.focus_anchor_after_load = True
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.evidence_columns.show(self.points[max(0, self.problems.current())])
        self.show_problem_notice(self.points[max(0, self.problems.current())])
        self.load()

    def wheel(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    @property
    def current_path(self):
        return self.source.get()

    def show_document(self, document, issues):
        key = (document.file_id, document.signature, tuple(document.paths), tuple(issues), document.reviewed)
        if self.document_key == key:
            return
        self.document_key = key
        self.document = document
        self.points = anchors(document, issues)
        self.source.configure(values=document.paths)
        self.source.set(next((p for p in document.paths if Path(p).is_file()), document.paths[0] if document.paths else ""))
        self.problems.configure(values=[(p.status or "字段核对") + "｜" + p.message for p in self.points])
        self.problems.current(0)
        self.auto_source = True
        self.choose_problem()

    def clear(self):
        self.generation += 1
        self.invalidate_draw()
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        self.document = None
        self.document_key = None
        self.image = None
        self.canvas.delete("all")
        self.source.set("")
        self.problems.set("")
        self.evidence_columns.clear()
        self.problem_notice.set("选择记录后查看具体问题")
        self.message.set("选择记录即可核对原件")

    def choose_problem(self, _=None):
        if self.document is None or not getattr(self, "points", None):
            return
        self.anchor = self.points[max(0, self.problems.current())]
        self.page = self.anchor.page_index
        self.evidence_columns.show(self.anchor)
        self.show_problem_notice(self.anchor)
        self.load()

    def show_problem_notice(self, point):
        state = point.status or "字段核对"
        text = state
        if point.message and point.message not in state:
            text += "\n" + point.message
        reasons = list(dict.fromkeys(point.basis))
        if reasons:
            text += "\n依据：" + reasons[0] + (f"（另{len(reasons)-1}条依据见下方对照）" if len(reasons) > 1 else "")
        if point.action:
            text += "\n建议：" + point.action
        self.problem_notice.set(text)
        handled = state.startswith(("已人工修正", "已人工确认"))
        color, background = ("#24557a", "#eaf2f8") if handled or point.severity == "INFO" else (
            ("#a61b1b", "#fdeaea") if point.severity == "ERROR" else ("#8a4b08", "#fff4dc"))
        self.problem_label.configure(foreground=color, background=background)

    def activate_evidence(self, source_name, fragment=None):
        if self.document is None or not getattr(self, "points", None):
            return
        problem = self.points[max(0, self.problems.current())]
        source = fragment if source_name == "fragment" else next((s for s in problem.sources if s.get("source", "ocr") == source_name or
                       (source_name == "ocr" and str(s.get("source", "")).startswith("ocr_"))), None)
        if source is None:
            return
        from dataclasses import replace
        self.anchor = replace(problem, page_index=source.get("page_index") or 0,
            bbox=tuple(source["bbox"]) if source.get("bbox") else None,
            coordinate_space=source.get("coordinate_space"),
            page_size=tuple(source["page_size"]) if source.get("page_size") else None,
            rotation=source.get("rotation"), source_name="pdf_text" if fragment else source_name)
        self.page = self.anchor.page_index
        self.focus_anchor_after_load = True
        self.load()

    def load(self):
        if self.document is None:
            return
        self.generation += 1
        self.invalidate_draw()
        token = self.generation
        self.image = None
        self.canvas.delete("all")
        self.message.set("正在加载原件…")
        if self.pending:
            self.after_cancel(self.pending)
        if self.future:
            self.future.cancel()
        reference = SourceReference(self.document.file_id, self.document.file_hash, self.source.get())
        candidates = list(self.document.paths) if getattr(self, "auto_source", False) else []
        self.auto_source = False
        page = self.page
        renderer = self.renderer
        results = self.results
        edge = 2400 if self.large else 1400
        def submit():
            self.pending = None
            def work():
                try:
                    selected = reference
                    for path in candidates:
                        try:
                            if sha256_path(Path(path)) == reference.file_hash:
                                selected = SourceReference(reference.file_id, reference.file_hash, path)
                                break
                        except OSError:
                            continue
                    image, count = renderer.render(selected, page, edge=edge)
                    result = image, count, selected.path
                except Exception as error:
                    result = error
                results.put((token, result))
            self.future = self.executor.submit(work)
        self.pending = self.after(160, submit)

    def poll(self):
        if self.closed:
            return
        try:
            while True:
                token, result = self.results.get_nowait()
                if token != self.generation:
                    continue
                if isinstance(result, Exception):
                    self.message.set("无法预览：" + str(result) + "。可重新定位或在文件夹中查看。")
                    if isinstance(result, SourceChangedError):
                        self.owner.source_changed(self.document.file_id)
                else:
                    self.image, self.count, selected_path = result
                    self.source.set(selected_path)
                    self.zoom = 1
                    self.draw()
        except queue.Empty:
            pass
        self.poll_draw()
        self.poll_id = self.after(60, self.poll)

    @staticmethod
    def wrap(label, width):
        if int(label.cget("wraplength")) != width:
            label.configure(wraplength=width)

    def invalidate_draw(self):
        self.draw_version += 1
        self.draw_request = None
        self.photo_key = None
        self.photo = None
        if self.resize_pending is not None:
            self.after_cancel(self.resize_pending)
            self.resize_pending = None

    def draw(self, delay=0):
        if self.closed or self.image is None:
            return
        self.draw_version += 1
        if self.resize_pending is not None:
            self.after_cancel(self.resize_pending)
            self.resize_pending = None
        image = self.image
        box = project_box(self.anchor, image.width, image.height) if self.page == self.anchor.page_index else None
        crop = None
        width, height = image.size
        if self.region and box:
            margin = 25
            x, y, r, b = box
            crop = (max(0, int(x-margin)), max(0, int(y-margin)), min(image.width, int(r+margin)), min(image.height, int(b+margin)))
            width, height = crop[2]-crop[0], crop[3]-crop[1]
            box = (x-crop[0], y-crop[1], r-crop[0], b-crop[1])
        width_scale = max(50, self.canvas.winfo_width()-12)/width
        scale = (width_scale if self.fit_mode == "width" else min(width_scale,
                    max(50, self.canvas.winfo_height()-12)/height)) * self.zoom
        size = (max(1, int(width*scale)), max(1, int(height*scale)))
        key = (self.generation, id(image), crop, size)
        self.draw_request = (self.draw_version, key, image, crop, size, box, scale)
        if delay:
            self.resize_pending = self.after(delay, self.submit_draw)
        else:
            self.submit_draw()

    @staticmethod
    def resample(image, crop, size):
        # Workers receive PIL data only; all Tk operations stay in poll_draw.
        from PIL import Image
        if crop is not None:
            image = image.crop(crop)
        return image.resize(size, Image.Resampling.LANCZOS)

    def submit_draw(self):
        self.resize_pending = None
        if self.closed or self.draw_request is None or self.resize_future is not None:
            return
        request = self.draw_request
        self.draw_request = None
        if request[1] == self.photo_key:
            self.apply_draw(request, None)
            return
        self.resize_future = (request, self.resize_executor.submit(self.resample, *request[2:5]))

    def poll_draw(self):
        if self.closed:
            return
        if self.resize_future is not None:
            request, future = self.resize_future
            if future.done():
                self.resize_future = None
                try:
                    scaled = future.result()
                except Exception as error:
                    if request[0] == self.draw_version:
                        self.message.set("无法缩放预览：" + str(error))
                else:
                    if request[0] == self.draw_version:
                        self.apply_draw(request, scaled)
        if self.draw_request is not None and self.resize_pending is None:
            self.submit_draw()

    def apply_draw(self, request, scaled):
        from PIL import ImageTk
        _, key, _, _, size, box, scale = request
        if scaled is not None:
            photo = ImageTk.PhotoImage(scaled, master=self.canvas)
            if self.canvas.find_withtag("source-image"):
                self.canvas.itemconfigure("source-image", image=photo)
            else:
                self.canvas.create_image(6, 6, image=photo, anchor="nw", tags=("source-image",))
            self.photo = photo
            self.photo_key = key
        if box:
            coords = tuple(v*scale+6 for v in box)
            color = SOURCE_COLORS.get(self.anchor.source_name, "#b45309")
            if self.canvas.find_withtag("source-highlight"):
                self.canvas.coords("source-highlight", *coords)
                self.canvas.itemconfigure("source-highlight", outline=color, state="normal")
            else:
                self.canvas.create_rectangle(*coords, outline=color, width=3, tags=("source-highlight",))
        else:
            self.canvas.itemconfigure("source-highlight", state="hidden")
        self.canvas.configure(scrollregion=(0, 0, size[0]+12, size[1]+12))
        if getattr(self, "focus_anchor_after_load", False):
            self.focus_anchor_after_load = False
            if box and not self.region:
                self.canvas.yview_moveto(max(0, (box[1]*scale-self.canvas.winfo_height()*.25)/(size[1]+12)))
        self.message.set(f"第 {self.page+1}/{self.count} 页 · " +
            (("蓝色：PDF" if self.anchor.source_name == "pdf_text" else "橙色：OCR") + "证据区域" if box else "暂无可靠区域定位，显示整页"))

    def fit(self):
        self.fit_mode = "page"
        self.zoom = 1
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.draw()

    def fit_width(self):
        self.fit_mode = "width"
        self.zoom = 1
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.draw()

    def scale(self, factor):
        self.zoom = min(6, max(.25, self.zoom*factor))
        self.draw()

    def toggle_region(self):
        self.region = not self.region
        self.fit()

    def turn(self, step):
        self.page = min(self.count-1, max(0, self.page+step))
        self.load()

    def cleanup(self, event):
        if event.widget is self and not self.closed:
            self.closed = True
            self.generation += 1
            self.invalidate_draw()
            self.after_cancel(self.poll_id)
            if self.pending:
                self.after_cancel(self.pending)
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.resize_executor.shutdown(wait=False, cancel_futures=True)
            self.resize_future = None
