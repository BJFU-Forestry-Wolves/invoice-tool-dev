"""User library. Only explicit export writes to a chosen destination."""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from invoice_core.errors import CoreError
from invoice_core.files import DEFAULT_NAME_TEMPLATE, render_target_filename, sha256_path
from invoice_core.models import Document, SequenceEntry, Workspace
from invoice_core.preview import SourceReference
from invoice_core.reports import (
    DEFAULT_COLUMNS,
    business_rows,
    validate_settings,
    write_business_workbook,
)
from studio import review
from studio.reader import problems, read_invoice, renderer, validate

SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".pdf", ".tif", ".tiff", ".webp"}


def encode(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def stamp():
    return datetime.now().isoformat(timespec="seconds")


def safe_cell(v):
    return "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v


def short(text, limit):
    return (text[:limit] if text else "").strip(" .")


class Library:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.originals = self.root / "originals"
        self.originals.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "library.sqlite3", timeout=8)
        self.db.row_factory = sqlite3.Row
        existed = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='records'").fetchone()
        if existed:
            try:
                review.upgrade(self.db, self.root)
            except Exception:
                self.close()
                raise
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS records (
              id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
              ext TEXT NOT NULL, added TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
              fields TEXT NOT NULL DEFAULT '{}', issues TEXT NOT NULL DEFAULT '[]',
              method TEXT NOT NULL DEFAULT '', raw TEXT NOT NULL DEFAULT '', pages INTEGER NOT NULL DEFAULT 1,
              exported TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
              edits TEXT NOT NULL DEFAULT '{}', duration INTEGER NOT NULL DEFAULT 0,
              revision INTEGER NOT NULL DEFAULT 0, reviewed INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS by_state ON records(archived,state);
            CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, path TEXT NOT NULL, created TEXT, count INTEGER, total TEXT, items TEXT);
        """)
        if not existed:
            review.upgrade(self.db, self.root, fresh=True)

    def close(self):
        self.db.close()

    def row(self, ident):
        row = self.db.execute("SELECT * FROM records WHERE id=?", (int(ident),)).fetchone()
        if not row:
            raise ValueError("记录已不存在，请刷新列表")
        return row

    def path(self, row):
        p = self.originals / (row["digest"] + row["ext"])
        if (
            not re.fullmatch("[0-9a-f]{64}", row["digest"])
            or row["ext"] not in SUFFIXES
            or not p.resolve().is_relative_to(self.originals)
        ):
            raise ValueError("文件引用无效")
        return p

    def verified(self, row):
        p = self.path(row)
        if not p.is_file() or sha256_path(p) != row["digest"]:
            raise ValueError("本地副本缺失或已改变，请重新导入原件")
        return p

    def data(self, row, detail=False):
        result = {
            k: row[k]
            for k in (
                "id",
                "name",
                "added",
                "state",
                "method",
                "pages",
                "exported",
                "archived",
                "duration",
            )
        }
        result.update(fields=json.loads(row["fields"]), issues=json.loads(row["issues"]))
        draft = row["draft"] if "draft" in row.keys() else self.db.execute(
            "SELECT 1 FROM review_drafts WHERE id=?", (row["id"],)).fetchone()
        result.update(revision=row["revision"], reviewed=bool(row["reviewed"]), hasDraft=bool(draft))
        if draft:
            result.update(state="review", issues=[*result["issues"], "有未确认草稿"])
        if detail:
            result.update(review.detail(self, row))
            result.update(raw=row["raw"], edited=list(json.loads(row["edits"])))
        return result

    def listing(self):
        sql = "SELECT id,name,added,state,method,pages,exported,archived,duration,fields,issues,revision,reviewed,EXISTS(SELECT 1 FROM review_drafts d WHERE d.id=records.id) AS draft FROM records ORDER BY id DESC"
        return [self.data(r) for r in self.db.execute(sql)]

    def add(self, path):
        p = Path(path)
        ext = p.suffix.lower()
        size = p.stat().st_size
        if ext not in SUFFIXES or not p.is_file():
            raise ValueError("不支持该文件格式")
        if not 0 < size <= 100 * 1024**2:
            raise ValueError("文件为空或超过 100 MB")
        stage = self.originals / (uuid.uuid4().hex + ".import")
        tmp = stage.open("xb")
        try:
            with tmp, p.open("rb") as source:
                shutil.copyfileobj(source, tmp)
            digest = sha256_path(stage)
            row = self.db.execute("SELECT * FROM records WHERE digest=?", (digest,)).fetchone()
            dest = self.path(row) if row else self.originals / (digest + ext)
            if not dest.exists() or sha256_path(dest) != digest:
                os.replace(stage, dest)
            with self.db:
                if row:
                    self.db.execute("UPDATE records SET archived=0,revision=revision+archived WHERE id=?", (row["id"],))
                    return dict(
                        id=row["id"], duplicate=not row["archived"], restored=bool(row["archived"])
                    )
                ident = self.db.execute(
                    "INSERT INTO records(digest,name,ext,added) VALUES (?,?,?,?)",
                    (digest, p.name, ext, stamp()),
                ).lastrowid
                return dict(id=ident, duplicate=False, restored=False)
        finally:
            stage.unlink(missing_ok=True)

    def recognize(self, ident, progress=lambda *_: None, force=False):
        row = self.row(ident)
        started = time.perf_counter()
        if row["archived"]:
            raise ValueError("请先恢复发票")
        if not force and row["state"] in ("ready", "review"):
            return self.data(row)
        try:
            result = read_invoice(self.verified(row), row["digest"], progress, force_ocr=force)
            edits = json.loads(row["edits"])
            fields = validate({**result["fields"], **edits})
            reasons = (
                result["issues"] if not edits else list(dict.fromkeys(
                    problems(fields) + [s for s in result["issues"] if not s.startswith("缺少")]
                    + ["已保留手动修改，请核对新结果"]))
            )
            state = "review" if reasons else "ready"
            if hasattr(progress, "checkpoint"):
                progress.checkpoint()
            with self.db:
                review.record_scan(self, row, result)
                self.db.execute(
                    "UPDATE records SET state=?,fields=?,issues=?,method=?,pages=?,raw=?,duration=?,exported=? WHERE id=?",
                    (
                        state,
                        encode(fields),
                        encode(reasons),
                        result["method"],
                        result["pages"],
                        result["raw"],
                        round(1000 * (time.perf_counter() - started)),
                        "",
                        ident,
                    ),
                )
        except CoreError:
            raise
        except Exception as err:
            if row["state"] in ("ready", "review") or str(err).startswith("CONFLICT"):
                raise ValueError("重识别未成功，已保留之前的数据。" + str(err)[:160]) from err
            with self.db:
                self.db.execute(
                    "UPDATE records SET state=?,issues=? WHERE id=?",
                    ("failed", encode([friendly(err)]), ident),
                )
        return self.data(self.row(ident))

    def edit(self, ident, fields):
        row = self.row(ident)
        old = json.loads(row["fields"])
        patch = {k: {"op": "set", "value": str(v)} if v else {"op": "clear"}
                 for k, v in fields.items() if v != old.get(k, "")}
        return review.save(self, ident, row["revision"], patch, confirm=True)

    def archive(self, ids, archived):
        with self.db:
            self.db.executemany(
                "UPDATE records SET archived=?,revision=revision+1 WHERE id=?", [(int(bool(archived)), i) for i in ids]
            )

    def preview(self, ident, page):
        row = self.row(ident)
        ref = SourceReference(str(ident), row["digest"], str(self.verified(row)))
        image, count = renderer.render(ref, int(page), edge=1650)
        from invoice_core.preview import ProblemAnchor, project_box

        boxes = {}
        for key, options in review.lookup(self.db, "SELECT items FROM field_candidates WHERE id=?", ident).items():
            for index, c in enumerate(options):
                if c["page"] != int(page):
                    continue
                anchor = ProblemAnchor(key, "", int(page), c["bbox"], c["space"], c["size"], c["rotation"])
                box = project_box(anchor, image.width, image.height)
                if box:
                    boxes[f"{key}:{index}"] = [x / size for x, size in zip(box, image.size * 2)]
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=89)
        return dict(
            image="data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"),
            count=count, boxes=boxes,
        )

    def history(self):
        return [
            dict(r)
            for r in self.db.execute("SELECT id,path,created,count,total FROM batches ORDER BY id DESC")
        ]

    @staticmethod
    def _create_stage(destination):
        # On Windows os.access(W_OK) can be true even when mkdir is denied.
        # tempfile.mkdtemp can then retry PermissionError up to TMP_MAX times.
        # A fresh UUID and exclusive mkdir let us fail on the first I/O error.
        stage = destination / (".piaojian-" + uuid.uuid4().hex)
        stage.mkdir(mode=0o700)
        return stage

    def default_destination(self, downloads):
        """Probe the actual engine's access before showing an export location."""
        candidate = Path(downloads)
        try:
            probe = self._create_stage(candidate)
            try:
                test_file = probe / ".write-test"
                with test_file.open("xb"):
                    pass
                test_file.unlink()
            finally:
                probe.rmdir()
        except OSError:
            # Only suggest this path. No document is written until confirmation.
            return {"path": str(self.root.parent / "票笺导出"), "fallback": True}
        return {"path": str(candidate), "fallback": False}

    def export(self, ids, destination, *, copies=True, extended=False, uploader="", progress=None):
        destination = Path(destination).resolve()
        uploader = short(str(uploader), 60)
        if self.root == destination or destination.is_relative_to(self.root):
            raise ValueError("请选择票据库之外的导出文件夹")
        ids = list(dict.fromkeys(int(i) for i in ids))
        if not ids:
            raise ValueError("请先选择发票")
        records = []
        numbers = set()
        for index, ident in enumerate(ids, 1):
            if progress:
                progress("正在校验原件", index, len(ids))
            row = self.row(ident)
            values = json.loads(row["fields"])
            if self.db.execute("SELECT 1 FROM review_drafts WHERE id=?", (ident,)).fetchone():
                raise ValueError("请先确认或放弃草稿")
            if row["archived"] or row["state"] != "ready" or problems(validate(values)):
                raise ValueError("请先核对所选发票，再导出")
            if values["number"] in numbers:
                raise ValueError("所选发票中有相同票号，请仅保留一份")
            numbers.add(values["number"])
            records.append((row, values, self.verified(row)))
        records.sort(key=lambda x: (x[1]["date"], x[0]["id"]))
        try:
            destination.mkdir(parents=True, exist_ok=True)
            stage = self._create_stage(destination)
        except (PermissionError, FileNotFoundError, NotADirectoryError, FileExistsError) as exc:
            raise ValueError(
                "无法在所选位置创建文件夹。请点击「更改」，选择有写入权限的目录后重试。"
            ) from exc
        now = datetime.now()
        final = destination / ("报销附件_" + now.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:5])
        try:
            ws = Workspace(str(self.originals), str(stage), "")
            entries = []
            summary = []
            total = Decimal("0")
            for n, (r, v, p) in enumerate(records, 1):
                ident = "BX" + str(r["id"]).zfill(4)
                owner = v["uploader"] or uploader
                total += Decimal(v["amount"])
                ws.documents.append(
                    Document(
                        ident,
                        r["digest"],
                        [str(p)],
                        "invoice",
                        dict(
                            invoice_number=v["number"],
                            invoice_amount=v["amount"],
                            invoice_date=v["date"],
                            invoice_type=v["type"],
                        ),
                        reviewed=True,
                    )
                )
                ws.business_metadata[ident] = dict(uploader=owner, purpose=v["purpose"])
                entries.append(SequenceEntry(str(n).zfill(4), ident, [ident], "已单独确认附件"))
                if copies:
                    if progress:
                        progress("正在复制附件", n, len(records))
                    name = render_target_filename(
                        DEFAULT_NAME_TEMPLATE,
                        ident,
                        short(owner, 22) or "未填写",
                        short(v["purpose"], 48) or "未填写",
                        v["amount"],
                        "发票",
                        1,
                        1,
                        r["ext"],
                    )
                    target = stage / "发票" / v["date"][:7] / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(p, target)
                    if sha256_path(target) != r["digest"]:
                        raise ValueError("附件复制校验未通过，请重试")
                    summary.append([ident, owner, v["purpose"], v["amount"], name, "", ""])
            columns = list(DEFAULT_COLUMNS) + (["发票价税合计", "完整发票号码"] if extended else [])
            settings = validate_settings({"columns": columns})
            ws.export_settings = settings
            rows = business_rows(ws, entries)
            for out, (_, v, _) in zip(rows, records, strict=True):
                out["values"]["日期"] = v["paid_date"]
                out["values"]["实付款"] = Decimal(v["paid"]) if v["paid"] else None
            if progress:
                progress("正在写入报销表", len(records), len(records))
            write_business_workbook(ws, stage / "报销顺序表.xlsx", rows, settings)
            if copies:
                with (stage / "summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(
                        [
                            "编号",
                            "上传者",
                            "用途",
                            "税后金额",
                            "发票重命名结果",
                            "订单重命名结果",
                            "缺失项",
                        ]
                    )
                    writer.writerows([[safe_cell(c) for c in line] for line in summary])
            if hasattr(progress, "checkpoint"):
                progress.checkpoint()
            stage.rename(final)
        except PermissionError as exc:
            raise ValueError("无法写入导出文件。请点击「更改」，选择有写入权限的目录后重试。") from exc
        finally:
            if stage.exists() and stage.parent == destination and stage.name.startswith(".piaojian-"):
                shutil.rmtree(stage, ignore_errors=True)
        with self.db:
            when = stamp()
            self.db.executemany("UPDATE records SET exported=? WHERE id=?", [(when, i) for i in ids])
            batch = self.db.execute(
                "INSERT INTO batches(path,created,count,total,items) VALUES(?,?,?,?,?)",
                (str(final), when, len(ids), str(total), encode(ids)),
            ).lastrowid
        return dict(id=batch, path=str(final), count=len(ids), total=str(total))


def friendly(err):
    if isinstance(err, PermissionError):
        return "没有文件读写权限，请检查文件和目录的访问权限"
    if isinstance(err, FileNotFoundError):
        return "找不到原件或导出目录，请重新选择"
    if isinstance(err, ValueError):
        return str(err)[:240]
    if "password" in str(err).lower():
        return "PDF 已加密，请先解锁后再导入"
    if "pdf" in type(err).__name__.lower() or "image" in type(err).__name__.lower():
        return "无法读取文件，请检查是否损坏或加密"
    return f"{type(err).__name__} · {str(err)[:170]}"
