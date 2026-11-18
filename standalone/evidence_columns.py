"""Wrapped, selectable evidence columns for one review item at a time."""
from __future__ import annotations

from tkinter import scrolledtext, ttk


SOURCE_COLORS = {"pdf_text": "#2563eb", "ocr": "#b45309"}
LAYOUT_LABELS = {"AUTO_REPAIRED": "已自动修复", "NEEDS_REVIEW": "建议人工核对", "UNCHANGED": "顺序正常"}


class EvidenceColumns(ttk.Panedwindow):
    def __init__(self, master, activate):
        super().__init__(master, orient="horizontal")
        self.activate = activate
        self.fields = {}
        self.fragment_bindings = []
        for key, title, color in (("pdf_text", "PDF 票面原文", SOURCE_COLORS["pdf_text"]),
                                  ("ocr", "OCR 辅助对照", SOURCE_COLORS["ocr"]),
                                  ("basis", "采用值 / 核验依据", "#334155")):
            card = ttk.Frame(self, padding=(3, 3))
            label = ttk.Label(card, text=title, foreground=color, cursor="hand2" if key != "basis" else "")
            label.pack(fill="x")
            text = scrolledtext.ScrolledText(card, height=7, width=1, wrap="word", state="disabled",
                                            foreground=color, font=("Microsoft YaHei UI", 9))
            text.pack(fill="both", expand=True)
            text.tag_configure("different", background="#fff1c2", foreground="#9a3412")
            if key != "basis":
                label.bind("<Button-1>", lambda _, name=key: self.activate(name))
                text.bind("<ButtonRelease-1>", lambda _, name=key, widget=text:
                          self.activate(name) if not widget.tag_ranges("sel") else None)
            self.fields[key] = text
            self.add(card, weight=1)
        self._placed = False
        def size(event):
            if not self._placed and event.width > 250:
                self._placed = True
                self.sashpos(0, event.width//3)
                self.sashpos(1, event.width*2//3)
        self.bind("<Configure>", size)

    def show(self, problem):
        from difflib import SequenceMatcher
        self._clear_fragments()
        values = {}
        for key in ("pdf_text", "ocr"):
            entries = [s for s in problem.sources if s.get("source", "ocr") == key or
                       (key == "ocr" and str(s.get("source", "")).startswith("ocr_"))]
            parts = []
            for source in entries:
                page = source.get("page_index")
                title = f"第{page+1}页" if isinstance(page, int) else "页码未知"
                parts.append(title + "\n" + (source.get("text") or "（未读取到文字）") +
                             ("\n规格：" + source["spec"] if source.get("spec") else ""))
                repair = source.get("layout_repair")
                if key == "pdf_text":
                    if repair:
                        parts[-1] += "\n排序：" + LAYOUT_LABELS.get(repair.get("status"), "待核对")
                        if repair.get("status") != "UNCHANGED":
                            parts[-1] += "\n\n修复前（旧提取）：\n" + repair.get("before_text", "")
                    else:
                        parts[-1] += "\n排序依据：需重新提取"
            values[key] = "\n\n".join(parts) if parts else "本项无该来源证据"
        lines = ["状态：" + (problem.status or "待核对")]
        if problem.original:
            lines.append("采用原文：\n" + problem.original)
        if problem.normalized:
            lines.append("规范名称：\n" + problem.normalized)
        lines.extend(problem.basis or ((problem.comparison or problem.message),))
        repair = problem.layout_repair
        if repair:
            lines += ["排序：" + LAYOUT_LABELS.get(repair.get("status"), "待核对"),
                      "排序规则：" + repair.get("rule_version", ""),
                      "修复不等于名称核验通过。", *repair.get("reasons", []),
                      "原顺序：" + " → ".join(repair.get("original_order", [])),
                      "建议顺序：" + " → ".join(repair.get("proposed_order", []))]
            if repair.get("status") == "NEEDS_REVIEW":
                lines.append("未采用的候选：\n" + repair.get("candidate_text", ""))
        values["basis"] = "\n\n".join(lines)
        for key, text in self.fields.items():
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", values[key])
        if repair:
            widget = self.fields["basis"]
            widget.insert("end", "\n\n点击片段编号定位：\n")
            for index, fragment in enumerate(repair.get("fragments", [])):
                tag = f"fragment_{index}"
                widget.tag_configure(tag, foreground=SOURCE_COLORS["pdf_text"], underline=True)
                binding = widget.tag_bind(tag, "<ButtonRelease-1>", lambda _, value=fragment: self._fragment(value))
                self.fragment_bindings.append((tag,binding))
                widget.insert("end", "[" + fragment["fragment_id"] + "] " + fragment["text"] + "\n", tag)
        # Differences are display-only and never participate in recognition.
        if all(any(s.get("source") == key for s in problem.sources) for key in ("pdf_text", "ocr")):
            a, b = values["pdf_text"], values["ocr"]
            if max(len(a), len(b)) <= 12000:
                for tag, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                    if tag != "equal":
                        if i != j:
                            self.fields["pdf_text"].tag_add("different", f"1.0+{i}c", f"1.0+{j}c")
                        if k != l:
                            self.fields["ocr"].tag_add("different", f"1.0+{k}c", f"1.0+{l}c")
        for text in self.fields.values():
            text.configure(state="disabled")

    def _fragment(self, fragment):
        self.activate("fragment", fragment)
        return "break"

    def clear(self):
        self._clear_fragments()
        for text in self.fields.values():
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.configure(state="disabled")

    def _clear_fragments(self):
        for tag, binding in self.fragment_bindings:
            self.fields["basis"].tag_unbind(tag,"<ButtonRelease-1>",binding)
            self.fields["basis"].tag_delete(tag)
        self.fragment_bindings.clear()
