"""Read-only business-group inventory and member inspection."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, scrolledtext

from .auto_link import MODES
from .models import KINDS
from .review import document_issues, group_summary
from .sequence import sequence_entries


def group_inventory(workspace):
    numbers = {entry.item_id: entry.sequence for entry in sequence_entries(workspace)}
    result, counts = [], dict(confirmed=0, manual=0, automatic=0, orders=0, invoices=0, invalid=0)
    seen = set()
    for group in workspace.groups:
        summary = group_summary(workspace, group)
        valid = summary["confirmed"]
        members = [workspace.document(fid) for fid in group.file_ids]
        orders = [d for d in members if d.effective_kind == "order"]
        invoices = [d for d in members if d.effective_kind == "invoice"]
        if valid:
            counts["confirmed"] += 1
            counts["automatic" if group.confirmation_method == "automatic" else "manual"] += 1
            for d in members:
                if d.file_id not in seen and d.effective_kind in ("order", "invoice"):
                    counts["orders" if d.effective_kind == "order" else "invoices"] += 1
                    seen.add(d.file_id)
        else:
            counts["invalid"] += 1
        times = [str(d.values.get("transaction_reference_time", d.values.get("payment_time")) or "") for d in orders]
        dates = [time[:10] for time in times if time]
        issues = list(dict.fromkeys([*summary.get("warnings", []),
            *(reason for d in members for reason in document_issues(workspace, d))]))
        search = " ".join([group.group_id, *(Path(p).name for d in members for p in d.paths),
            *(str(d.values.get("invoice_number") or "") for d in members),
            *(n for d in members for n in d.values.get("order_numbers", [])),
            *(name for d in members for name in d.values.get("items", []))]).casefold()
        result.append(dict(group=group, summary=summary, valid=valid, members=members, issues=issues,
            sequence=numbers.get(group.group_id, ""), date=min(dates) if dates else "",
            orders=len(orders), invoices=len(invoices), search=search))
    result.sort(key=lambda row: (not row["valid"], not bool(row["date"]), row["date"], row["group"].group_id))
    return counts, result


class GroupAuditWindow(tk.Toplevel):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        try:
            self._build(owner)
        except Exception:
            self.destroy()
            raise

    def _build(self, owner):
        self.title("业务组审查")
        self.geometry(f"{max(760, min(1120, int(self.winfo_screenwidth()*.9)))}x{max(500, min(700, int(self.winfo_screenheight()*.85)))}")
        self.minsize(760, 500)
        self.transient(owner.app)
        self.counts = tk.StringVar()
        self.search = tk.StringVar()
        self.method = tk.StringVar(value="全部方式")
        self.state = tk.StringVar(value="有效已确认")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        totals = ttk.Label(self, textvariable=self.counts, wraplength=1050)
        totals.grid(row=0, column=0, sticky="ew", padx=10, pady=8)
        self.bind("<Configure>", lambda event: totals.configure(wraplength=max(300, self.winfo_width()-20)) if event.widget is self else None)
        filters = ttk.Frame(self)
        filters.grid(row=1, column=0, sticky="ew", padx=10)
        for var, values in ((self.method, ("全部方式", "人工关联", "自动关联")), (self.state, ("有效已确认", "全部状态", "失效／已解除"))):
            combo = ttk.Combobox(filters, textvariable=var, values=values, state="readonly", width=14)
            combo.pack(side="left", padx=(0, 6))
            combo.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        ttk.Label(filters, text="搜索").pack(side="left")
        ttk.Entry(filters, textvariable=self.search).pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", lambda *_: self.refresh())
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.grid(row=2, column=0, sticky="nsew", padx=10, pady=8)
        left, right = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=2)
        self.groups = owner._tree(left, ("number", "method", "date", "orders", "invoices", "amount", "state"),
            ("序号／业务组", "关联方式／模式", "交易参考日期", "订单数", "发票数", "发票含税合计", "状态"),
            (130, 140, 120, 65, 65, 115, 110), 12)
        right.rowconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        right.columnconfigure(0, weight=1)
        member_frame = ttk.Frame(right)
        member_frame.grid(row=0, column=0, sticky="nsew")
        self.members = owner._tree(member_frame, ("name", "kind", "time", "time_type", "paid", "invoice_date", "amount", "number", "orders", "items"),
            ("文件名", "类型", "报销参考日期", "时间类型", "订单实付款", "开票日期", "价税合计", "发票号码", "订单号", "商品内容"),
            (200, 85, 155, 90, 100, 110, 100, 150, 150, 250), 8)
        actions = ttk.Frame(right)
        actions.grid(row=1, column=0, sticky="w", pady=6)
        ttk.Button(actions, text="查看原件", command=lambda: self.locate(True)).pack(side="left", padx=4)
        ttk.Button(actions, text="定位主列表", command=self.locate).pack(side="left", padx=4)
        self.details = scrolledtext.ScrolledText(right, height=12, wrap="word", state="disabled")
        self.details.grid(row=2, column=0, sticky="nsew")
        self.groups.bind("<<TreeviewSelect>>", self.select_group)
        self.members.bind("<<TreeviewSelect>>", self.select_member)
        self.members.bind("<Double-1>", lambda _: self.locate())
        self.rows = {}
        self.refresh()

    def refresh(self):
        if not self.owner.workspace:
            return
        counts, rows = group_inventory(self.owner.workspace)
        self.counts.set(f"有效已确认业务组 {counts['confirmed']} 组（人工 {counts['manual']}／自动 {counts['automatic']}）；订单 {counts['orders']} 份、发票 {counts['invoices']} 份；失效／已解除 {counts['invalid']} 组。单独确认附件不计为业务组。")
        selected = self.groups.selection()
        self.groups.delete(*self.groups.get_children())
        self.rows = {}
        for row in rows:
            group = row["group"]
            if self.state.get() == "有效已确认" and not row["valid"] or self.state.get() == "失效／已解除" and row["valid"]:
                continue
            if self.method.get() == "人工关联" and group.confirmation_method != "manual" or self.method.get() == "自动关联" and group.confirmation_method != "automatic":
                continue
            if self.search.get().strip().casefold() not in row["search"]:
                continue
            self.rows[group.group_id] = row
            method = "人工关联" if group.confirmation_method == "manual" else "自动／" + MODES.get(group.association_mode, group.association_mode)
            amount = row["summary"].get("payment_amount")
            self.groups.insert("", "end", iid=group.group_id, values=(row["sequence"] or group.group_id, method, row["date"], row["orders"], row["invoices"], amount if amount is not None else "", "关联已确定" if row["valid"] else "失效／已解除"))
        target = next((gid for gid in selected if gid in self.rows), next(iter(self.rows), None))
        if target:
            self.groups.selection_set(target)
        self.select_group()

    def select_group(self, _=None):
        selected = self.groups.selection()
        self.current = self.rows.get(selected[0]) if selected else None
        previous = self.members.selection()
        self.members.delete(*self.members.get_children())
        if not self.current:
            self.owner._set_text(self.details, "当前筛选下没有业务组。")
            return
        for document in self.current["members"]:
            v = document.values
            self.members.insert("", "end", iid=document.file_id, values=(Path(document.paths[0]).name if document.paths else document.file_id,
                KINDS[document.effective_kind], v.get("transaction_reference_time", v.get("payment_time")) or "",
                {"payment": "付款时间", "purchase": "下单时间", "creation": "创建时间", "completion": "成交时间"}.get(v.get("transaction_time_type"), ""),
                v.get("order_paid_amount") if v.get("order_paid_amount") is not None else "", v.get("invoice_date") or "",
                v.get("invoice_amount") if v.get("invoice_amount") is not None else "", v.get("invoice_number") or "",
                "；".join(v.get("order_numbers", [])), "；".join(v.get("normalized_items") or v.get("items", []))))
        target = next((fid for fid in previous if self.members.exists(fid)), next(iter(self.members.get_children()), None))
        if target:
            self.members.selection_set(target)
        self.select_member()

    def select_member(self, _=None):
        if not self.current:
            return
        row = self.current
        group = row["group"]
        text = ("关联已确定" if row["valid"] else "关联失效／已解除") + "\n"
        text += "字段仍需核对：\n" + ("\n".join(row["issues"]) if row["issues"] else "无已记录的字段疑点")
        text += "\n\n关联依据：\n" + ("\n".join(group.association_evidence) or "人工建立业务组")
        selected = self.members.selection()
        if selected:
            document = self.owner.workspace.document(selected[0])
            values = document.values
            def display(value):
                return str(value) if value is not None and value != "" else "未识别"
            text += "\n\n成员字段详情：\n类型：" + KINDS[document.effective_kind]
            text += "\n字段核对状态：" + ("已人工确认，原来源差异保留" if document.reviewed else "待核对")
            if document.effective_kind == "order":
                text += "\n订单号：" + ("；".join(values.get("order_numbers", [])) or "未识别")
                text += "\n报销参考日期：" + display(values.get("transaction_reference_time", values.get("payment_time")))
                text += "\n时间类型：" + {"payment": "付款时间", "purchase": "下单时间", "creation": "创建时间", "completion": "成交时间"}.get(values.get("transaction_time_type"), "未标注")
                text += "\n订单实付款：" + display(values.get("order_paid_amount"))
            if document.effective_kind == "invoice":
                text += "\n发票号码：" + display(values.get("invoice_number"))
                text += "\n开票日期：" + display(values.get("invoice_date"))
                text += "\n发票价税合计：" + display(values.get("invoice_amount"))
            text += "\n商品原文：\n" + ("\n".join(values.get("items", [])) or "未识别")
            text += "\n规范商品名称：\n" + ("\n".join(values.get("normalized_items", [])) or "未识别")
            text += "\n原件来源：\n" + "\n".join(document.paths)
            problems = document_issues(self.owner.workspace, document)
            if problems:
                text += "\n成员现存问题：\n" + "\n".join(problems)
        self.owner._set_text(self.details, text)

    def locate(self, large=False):
        selected = self.members.selection()
        if not selected:
            return
        fid = selected[0]
        owner = self.owner
        owner.kind_filter.set("全部类型")
        owner.state_filter.set("全部状态")
        owner.search.set("")
        owner.refresh()
        owner.files.selection_set(fid)
        owner.files.focus(fid)
        owner.files.see(fid)
        owner.show_details()
        if large:
            owner.open_large()
        else:
            owner.app.lift()
