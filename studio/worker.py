"""Private stdio bridge. No web server, URL or external OCR endpoint."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import review
from studio.library import Library, encode, friendly


def dispatch(lib, method, p, progress):
    if method == "recognition.capabilities":
        return {"engines": [{"id": "rapid", "available": True, "devices": ["cpu"]}]}
    if method == "recognition.run":
        if p.get("engine", "rapid") != "rapid":
            raise ValueError("ENGINE_UNAVAILABLE 当前版本仅支持内置识别")
        ids = p.get("ids")
        if ids is not None:
            return {"items": [lib.recognize(i, progress, bool(p.get("force"))) for i in ids]}
        if "revision" in p:
            review.checked(lib, p["id"], p["revision"])
        method = "read"
    if method == "review.detail":
        method = "detail"
    if method == "review.queue":
        rows = {r["id"]: r for r in lib.listing() if not r["archived"]}
        return [i for i in dict.fromkeys(p.get("ids", rows)) if i in rows]
    if method == "review.history":
        return review.history(lib.db, p["id"])
    if method in ("review.save", "review.draft.save", "review.draft.discard"):
        return review.save(lib, p["id"], p["revision"],
                           {} if method.endswith("discard") else p["patch"],
                           method == "review.save" and p.get("confirm") is True)
    if method == "list":
        return lib.listing()
    if method == "add":
        return lib.add(p["path"])
    if method == "read":
        return lib.recognize(p["id"], progress, bool(p.get("force")))
    if method == "detail":
        return lib.data(lib.row(p["id"]), True)
    if method == "preview":
        return lib.preview(p["id"], p.get("page", 0))
    if method == "save":
        return lib.edit(p["id"], p["fields"])
    if method == "archive":
        lib.archive(p["ids"], p["archive"])
        return True
    if method == "history":
        return lib.history()
    if method == "original":
        return str(lib.verified(lib.row(p["id"])))
    if method == "default_destination":
        return lib.default_destination(p["downloads"])
    if method == "export":
        return lib.export(
            p["ids"],
            p["destination"],
            progress=progress,
            copies=p.get("copies", True),
            extended=p.get("extended", False),
            uploader=p.get("uploader", ""),
        )
    raise ValueError("无法识别的操作")


def run():
    root = Path(sys.argv[1]).resolve()
    os.environ["LOCALAPPDATA"] = str(root)
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    pipe = sys.stdout
    sys.stdout = sys.stderr

    def send(obj):
        print(encode(obj), file=pipe, flush=True)

    lib = Library(root)
    try:
        send({"ready": True, "versions": [1]})
        for line in sys.stdin:
            ident = None
            envelope = {}
            try:
                cmd = json.loads(line)
                ident = cmd["seq"]
                if "v" in cmd:
                    envelope = {"v": 1, "task_id": cmd["task_id"]}
                    if cmd["v"] != 1:
                        raise ValueError("VERSION 不支持的接口版本")

                def progress(stage, page, pages):
                    send(dict(**envelope, seq=ident, progress=dict(stage=stage, page=page, pages=pages)))

                data = dispatch(lib, cmd["method"], cmd.get("payload", {}), progress)
                send(dict(**envelope, seq=ident, result=data))
            except Exception as exc:
                if os.environ.get("PIAO_TEST"):
                    traceback.print_exc(file=sys.stderr)
                send(dict(**envelope, seq=ident, error=friendly(exc), code=next((k for k in ("VERSION","CONFLICT","ENGINE_UNAVAILABLE") if str(exc).startswith(k)), "INVALID")))
    finally:
        lib.close()


if __name__ == "__main__":
    run()
