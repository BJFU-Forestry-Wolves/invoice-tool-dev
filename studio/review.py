"""Local review state. One writer, optimistic revisions and transactional snapshots."""
import json
import sqlite3
import time
import uuid
from contextlib import closing

from studio.reader import FORM_FIELDS, problems, validate


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def upgrade(db, root, fresh=False):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > 5:
        raise ValueError("此票夹需要更新版本的票笺")
    if version == 5:
        return
    existing = not fresh and db.execute("SELECT 1 FROM sqlite_master WHERE name='records'").fetchone()
    if existing:
        snapshot = root / ("library-before-050-" + uuid.uuid4().hex + ".sqlite3")
        with closing(sqlite3.connect(snapshot)) as target:
            db.backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("票夹备份校验失败，已停止升级")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if existing:
            db.execute("ALTER TABLE records ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE records ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
        db.execute("""CREATE TABLE recognition_results(
            id INTEGER PRIMARY KEY, current TEXT NOT NULL, previous TEXT, version INTEGER NOT NULL)""")
        db.execute("CREATE TABLE field_candidates(id INTEGER PRIMARY KEY, items TEXT NOT NULL)")
        db.execute("CREATE TABLE field_overrides(id INTEGER PRIMARY KEY, fields TEXT NOT NULL)")
        db.execute("CREATE TABLE review_drafts(id INTEGER PRIMARY KEY, patch TEXT NOT NULL)")
        db.execute("""CREATE TABLE review_history(
            seq INTEGER PRIMARY KEY, id INTEGER NOT NULL, revision INTEGER NOT NULL,
            at INTEGER, action TEXT, changes TEXT)""")
        db.execute("CREATE INDEX review_record ON review_history(id,seq)")
        if existing:
            for r in db.execute("SELECT id,edits FROM records WHERE edits!='{}'"):
                db.execute("INSERT INTO field_overrides VALUES (?,?)", (r["id"], pack(json.loads(r["edits"]))))
        db.execute("PRAGMA user_version=5")


def history(db, ident):
    return [dict(revision=r["revision"], at=r["at"], action=r["action"], changes=json.loads(r["changes"]))
            for r in db.execute("SELECT * FROM review_history WHERE id=? ORDER BY seq DESC LIMIT 100", (ident,))]


def bump(lib, row, action, changes):
    rev = row["revision"]
    ident = row["id"]
    updated = lib.db.execute("UPDATE records SET revision=revision+1 WHERE id=? AND revision=? AND archived=0",
                             (ident, rev))
    if updated.rowcount != 1:
        raise ValueError("CONFLICT 票据已变化，请重新打开核对页")
    lib.db.execute("INSERT INTO review_history(id,revision,at,action,changes) VALUES(?,?,?,?,?)",
                   (ident, rev + 1, int(time.time()), action, pack(changes)))


def lookup(db, sql, ident):
    result = db.execute(sql, (ident,)).fetchone()
    return json.loads(result[0]) if result and result[0] else {}


def detail(lib, row):
    ident = row["id"]
    db = lib.db
    auto = lookup(db, "SELECT current FROM recognition_results WHERE id=?", ident)
    previous = lookup(db, "SELECT previous FROM recognition_results WHERE id=?", ident)
    candidates = lookup(db, "SELECT items FROM field_candidates WHERE id=?", ident)
    manual = lookup(db, "SELECT fields FROM field_overrides WHERE id=?", ident)
    draft = lookup(db, "SELECT patch FROM review_drafts WHERE id=?", ident)
    values = json.loads(row["fields"])
    sources = {}
    for k in FORM_FIELDS:
        if k in manual:
            sources[k] = "manual" if manual[k] else "cleared"
        elif not values.get(k):
            sources[k] = "unset"
        elif k not in auto:
            sources[k] = "legacy"
        else:
            sources[k] = next((c["source"] for c in candidates.get(k, []) if c["value"] == auto[k]), "rule")
    return dict(automatic=auto, previous=previous, candidates=candidates, overrides=manual,
                draft=draft, sources=sources, digest=row["digest"])


def checked(lib, ident, revision):
    row = lib.row(ident)
    if row["archived"] or revision != row["revision"]:
        raise ValueError("CONFLICT 记录已变化，请重新打开核对页")
    return row


def save(lib, ident, revision, patch, confirm=False):
    row = checked(lib, ident, revision)
    if not isinstance(patch, dict):
        raise ValueError("字段格式无效")
    for k, change in patch.items():
        if k not in FORM_FIELDS or not isinstance(change, dict) or change.get("op") not in ("set", "clear", "reset"):
            raise ValueError("无效的字段修改")
        if change["op"] == "set":
            value = change.get("value")
            if not isinstance(value, str) or not value.strip() or len(value) > 1600:
                raise ValueError("请检查字段内容")
    db = lib.db
    if not confirm:
        with db:
            bump(lib, row, "draft" if patch else "discard", list(patch))
            if patch:
                db.execute("INSERT OR REPLACE INTO review_drafts VALUES(?,?)", (ident, pack(patch)))
            else:
                db.execute("DELETE FROM review_drafts WHERE id=?", (ident,))
        return dict(id=ident, revision=revision+1, hasDraft=bool(patch))
    lib.verified(row)
    state = detail(lib, row)
    old = json.loads(row["fields"])
    values, manual = dict(old), state["overrides"]
    for k, change in patch.items():
        if change["op"] == "reset":
            if k not in state["automatic"]:
                raise ValueError("历史记录缺少原识别值，请先重新识别")
            manual.pop(k, None)
            values[k] = state["automatic"][k]
        else:
            values[k] = manual[k] = change["value"] if change["op"] == "set" else ""
    values = validate(values)
    issues = problems(values)
    if issues:
        raise ValueError("；".join(issues))
    manual = {k: values[k] for k in manual if k in FORM_FIELDS}
    with db:
        bump(lib, row, "confirm", patch)
        db.execute("INSERT OR REPLACE INTO field_overrides VALUES (?,?)", (ident, pack(manual)))
        db.execute("DELETE FROM review_drafts WHERE id=?", (ident,))
        db.execute("""UPDATE records SET fields=?, edits=?, issues='[]', reviewed=1, state='ready',
                    method=?, exported=? WHERE id=?""",
                   (pack(values), pack(manual), row["method"] or "手动录入",
                    row["exported"] if values == old else "", ident))
    return lib.data(lib.row(ident))


def record_scan(lib, row, result):
    db, ident = lib.db, row["id"]
    bump(lib, row, "scan", {"method": result["method"]})
    db.execute("""INSERT INTO recognition_results(id,current,version) VALUES(?,?,1)
        ON CONFLICT(id) DO UPDATE SET previous=current,current=excluded.current,version=version+1""",
               (ident, pack(result["fields"])))
    db.execute("INSERT OR REPLACE INTO field_candidates VALUES(?,?)", (ident, pack(result.get("candidates", {}))))
    db.execute("UPDATE records SET reviewed=0 WHERE id=?", (ident,))
