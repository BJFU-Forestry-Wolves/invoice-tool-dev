"""Offline, paired evaluation on a frozen workspace and private annotations."""
import argparse
import json
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from order_date.cache_db import OCRCache
from order_date.hashing import sha256_path
from order_date.models import SourceFile
from standalone.extractor import classify_and_extract

FIELDS = ("number", "amount", "purchase", "payment")
KEYS = ("order_numbers", "order_paid_amount", "purchase_time", "payment_time")


def external(path):
    path = Path(path).resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError("评测数据必须在仓库外")
    return path


def groups(rows):
    # Connected components include different screenshots of the same order.
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for r in rows:
        for key in (r.get("group"), r["number"]):
            if key and key != "?":
                parent[find("f:" + r["hash"])] = find("g:" + key)
    parts = defaultdict(list)
    for r in rows:
        parts[find("f:" + r["hash"])].append(r)
    chunks = sorted(parts.values(), key=lambda c: min(r["hash"] for r in c))
    random.Random(20261212).shuffle(chunks)
    cut = max(1, min(len(chunks)-1, round(.7*len(chunks))))
    return {r["hash"]: "dev" if i < cut else "test"
            for i, chunk in enumerate(chunks) for r in chunk}


def norm(k, v):
    if v in (None, "", "?"):
        return v or None
    if k == "amount":
        d = Decimal(str(v))
        if not d.is_finite() or d < 0 or d != d.quantize(Decimal(".01")):
            raise ValueError("金额格式错误")
        return format(d, ".2f")
    if k in ("purchase", "payment"):
        return datetime.fromisoformat(v).isoformat(timespec="seconds") if ":" in v else datetime.strptime(v, "%Y-%m-%d").date().isoformat()
    return str(v).strip()


def predict(doc):
    d = doc["detected"]
    nums = d.get("order_numbers", [])
    if len(nums) > 1:
        rows = []
        for number in nums:
            row = dict(number=number, auto=[])
            for k in FIELDS[1:]:
                candidates = {c["value"] for a in d.get("order_regions", []) if a["number"] == number
                              for c in a["candidates"] if c["field"] == k}
                if len(candidates) == 1:
                    row[k] = candidates.pop()
            rows.append(row)
        return rows
    values = dict(zip(FIELDS, [nums[0] if len(nums) == 1 else None,
                               *(d.get(k) for k in KEYS[1:])]))
    if "purchase_time" not in d and d.get("transaction_time_type") == "purchase":
        values["purchase"] = d.get("transaction_reference_time")
    auto = [k for k, key in zip(FIELDS, KEYS) if values[k] is not None
            and doc["field_status"].get(key) == "AUTO_ACCEPTED"]
    # Score first review suggestions separately from automatic field decisions.
    if "purchase_time" not in d and not values["purchase"]:
        purchases = {c["value"] for c in d.get("time_candidates", []) if c["time_type"] == "purchase"}
        if len(purchases) == 1:
            values["purchase"] = purchases.pop()
    if values["amount"] is None:
        values["amount"] = next((c["value"] for c in d.get("order_paid_candidates", [])
                                 if c["match_method"] == "exact"), None)
    return [{**values, "auto": auto}]


def score(rows, predictions):
    counts = defaultdict(Counter)
    for h in sorted({r["hash"] for r in rows}):
        truth = [r for r in rows if r["hash"] == h]
        remaining = list(predictions[h])
        for r in truth:
            matches = [p for p in remaining if p.get("number") == r["number"] and r["number"] not in (None, "?")]
            p = remaining[0] if len(truth) == len(remaining) == 1 else matches[0] if len(matches) == 1 else {}
            if p:
                remaining.remove(p)
            for k in FIELDS:
                v, expected = norm(k, p.get(k)), norm(k, r[k])
                if expected == "?":
                    continue
                for name in ("all", r["category"]):
                    c = counts[name]
                    c[k+"_total"] += 1
                    c[k+"_correct"] += v == expected
                    c["corrections"] += v != expected
                    if expected is not None:
                        c["present"] += 1
                        c["miss"] += v is None
                    if k in p.get("auto", []):
                        c["auto"] += 1
                        c["wrong_auto"] += v != expected
                    if k in ("payment", "purchase") and expected:
                        c["times"] += 1
                        other = "payment" if k == "purchase" else "purchase"
                        c["confused"] += bool(v and v != expected and v == norm(other, r[other]))
                    if len(truth) > 1 and k != "number":
                        c["multi_fields"] += 1
                        c["cross"] += bool(v and v != expected and any(v == norm(k, t[k]) for t in truth if t is not r))
        counts["all"]["unassigned"] += sum(any(p.get(k) for k in FIELDS) for p in remaining)
    for c in counts.values():
        for num, den in [(k+"_correct", k+"_total") for k in FIELDS] + [
                ("miss", "present"), ("wrong_auto", "auto"), ("confused", "times"), ("cross", "multi_fields")]:
            c.setdefault(num, 0)
            c.setdefault(den, 0)
            c[num+"_rate"] = round(c[num]/c[den], 5) if c[den] else None
    return dict(counts)


def run(workspace, out, labels=None, vlm=None, coverage=False):
    ws = json.loads(external(workspace).read_text("utf-8-sig"))
    docs = {d["file_hash"]: d for d in ws["documents"] if d["active"] and not d["excluded"] and d["kind"] != "invoice"}
    out = external(out)
    out.mkdir(parents=True, exist_ok=False)
    if not docs:
        raise ValueError("未找到活动的订单样本")
    if not labels and not coverage:
        template = [dict(hash=h, path=d["paths"][0], group="", page=0, bbox=None,
                         category="hard", **dict.fromkeys(FIELDS, "TODO")) for h, d in docs.items()]
        (out/"labels.json").write_text(json.dumps(template, ensure_ascii=False, indent=2), "utf8")
        return
    rows = json.loads(external(labels).read_text("utf-8-sig")) if labels else []
    if (not rows and not coverage) or any(r["category"] not in ("normal", "hard") or any(r[k] == "TODO" for k in FIELDS) for r in rows):
        raise ValueError("请完成标注")
    for row in rows:
        if row["hash"] not in docs or not isinstance(row["page"], int) or row["page"] < 0:
            raise ValueError("标注原件或页码无效")
        box = row["bbox"]
        if box is not None and (len(box) != 4 or not (0 <= box[0] < box[2] and 0 <= box[1] < box[3])):
            raise ValueError("标注坐标无效")
        for k in FIELDS:
            norm(k, row[k])
    split = groups(rows) if labels else dict.fromkeys(docs, "unlabeled")
    presence = defaultdict(Counter)
    for h in split:
        siblings = [r for r in rows if r["hash"] == h]
        if len(siblings) > 1 and (len({r["number"] for r in siblings}) != len(siblings)
                                 or any(r["number"] in ("?", None, "") for r in siblings)):
            raise ValueError("同一原件的多单标注需唯一可辨的订单号")
    arms = {"baseline": {}, "rules": {}}
    if vlm:
        arms["assisted"] = {}
    copy = out/"copy.sqlite"
    with closing(sqlite3.connect(external(ws["cache_path"]).as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(copy)) as dest:
        src.backup(dest)
    with OCRCache(copy) as cache:
        for h in split:
            doc = docs[h]
            path = external(doc["paths"][0])
            cached = cache.get(h, ws["fingerprint"])
            if sha256_path(path) != h or not cached or not cached.pages:
                raise ValueError("原件或缓存不匹配")
            if any(r["page"] not in {p.page_index for p in cached.pages} for r in rows if r["hash"] == h):
                raise ValueError("标注页不在 OCR 缓存中")
            source = SourceFile("", path, path.name, h, path.suffix, path.stat().st_size, 0)
            current = classify_and_extract(source, cached.pages)
            for name, data in (("baseline", doc), ("rules", current)):
                presence[name]["documents"] += 1
                for key in KEYS:
                    presence[name][key] += data["detected"].get(key) not in (None, [], (), "")
                presence[name]["mixed"] += data["kind"] == "mixed"
            arms["baseline"][h] = predict(doc)
            arms["rules"][h] = predict(current)
            if vlm:
                arms["assisted"][h] = vlm(path, h, cached.pages, current, arms["rules"][h])
                presence["suggestions"]["documents"] += 1
                for k in FIELDS:
                    presence["suggestions"][k] += any(k in p.get("evidence", {}) for p in arms["assisted"][h])
    report = {s: {arm: score([r for r in rows if split[r["hash"]] == s], pred)
                  for arm, pred in arms.items()} for s in ("dev", "test")}
    if labels:
        report["combined"] = {arm: score(rows, pred) for arm, pred in arms.items()}
    if coverage:
        report = {"coverage_only": presence}
    for name, obj in (("split", split), ("predictions", arms), ("report", report)):
        (out/(name+".json")).write_text(json.dumps(obj, ensure_ascii=False, indent=2), "utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace")
    parser.add_argument("out")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--labels")
    mode.add_argument("--coverage", action="store_true")
    parser.add_argument("--vlm", nargs=3, metavar=("PYTHON", "MODEL_REVISION_DIR", "CACHE"))
    args = parser.parse_args()
    assistant = None
    if args.vlm:
        if not (args.labels or args.coverage) or external(args.out).exists():
            parser.error("请提供标注文件和独立新输出目录")
        from order_assist import Assistant
        assistant = Assistant(*map(external, args.vlm), external(args.out))
    try:
        run(args.workspace, args.out, args.labels, assistant, args.coverage)
    finally:
        if assistant:
            assistant.close()
