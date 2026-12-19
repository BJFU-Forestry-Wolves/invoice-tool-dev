"""Private stdio bridge. No web server, URL or external OCR endpoint."""

from __future__ import annotations

import json
import os
import sys
import traceback
from queue import Queue
from threading import Lock, Thread
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from invoice_core.errors import CoreError
from invoice_core.protocol import Session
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


METHODS = (
    "recognition.capabilities", "recognition.run", "review.detail", "review.queue",
    "review.history", "review.save", "review.draft.save", "review.draft.discard",
    "list", "add", "read", "detail", "preview", "save", "archive", "history",
    "original", "default_destination", "export",
)
ALIASES = {"document.import": "add", "preview.render": "preview", "export.execute": "export"}


def make_session(lib):
    def bind(method):
        def invoke(payload, context):
            context.checkpoint()
            try:
                value = dispatch(lib, ALIASES.get(method, method), payload, context)
                return json.loads(encode(value))
            except CoreError:
                raise
            except Exception as exc:
                if os.environ.get("PIAO_TEST"):
                    traceback.print_exc(file=sys.stderr)
                code = next((key for key in ("CONFLICT", "ENGINE_UNAVAILABLE")
                             if str(exc).startswith(key)), "INVALID")
                raise CoreError(code, friendly(exc)) from exc
        return invoke

    return Session({m: bind(m) for m in (*METHODS, *ALIASES)}, max_completed=16)


def run():
    root = Path(sys.argv[1]).resolve()
    os.environ["LOCALAPPDATA"] = str(root)
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    pipe = sys.stdout
    sys.stdout = sys.stderr

    send_lock = Lock()
    inbox = Queue(maxsize=32)

    def send(obj):
        if "progress" in obj:
            data = obj["progress"]
            if "current" in data:
                data.update(page=data["current"], pages=data["total"])
        with send_lock:
            print(encode(obj), file=pipe, flush=True)

    lib = Library(root)
    session = make_session(lib)

    def receive():
        # SQLite stays on the main thread. Only control messages bypass the queue.
        try:
            for line in sys.stdin:
                try:
                    cmd = json.loads(line)
                    if not isinstance(cmd, dict):
                        raise ValueError("Invalid request")
                except ValueError:
                    send(dict(seq=None, error="Invalid request", code="INVALID"))
                    continue
                if "v" in cmd and cmd.get("method") in ("task.status", "task.cancel"):
                    send(session.handle(cmd))
                else:
                    inbox.put(cmd)
        finally:
            inbox.put(None)

    try:
        send({"ready": True, "versions": [1]})
        Thread(target=receive, daemon=True).start()
        for cmd in iter(inbox.get, None):
            if "v" in cmd:
                send(session.handle(cmd, send))
                continue
            ident = cmd.get("seq")
            try:
                def progress(stage, page, pages):
                    send(dict(seq=ident, progress=dict(stage=stage, page=page, pages=pages)))

                data = dispatch(lib, cmd["method"], cmd.get("payload", {}), progress)
                send(dict(seq=ident, result=data))
            except Exception as exc:
                send(dict(seq=ident, error=friendly(exc), code="INVALID"))
    finally:
        lib.close()


if __name__ == "__main__":
    run()
