"""Private stdio bridge. No web server, URL or external OCR endpoint."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.library import Library, encode, friendly


def dispatch(lib, method, p, progress):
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
        send({"ready": True})
        for line in sys.stdin:
            ident = None
            try:
                cmd = json.loads(line)
                ident = cmd["seq"]

                def progress(stage, page, pages):
                    send(dict(seq=ident, progress=dict(stage=stage, page=page, pages=pages)))

                data = dispatch(lib, cmd["method"], cmd.get("payload", {}), progress)
                send(dict(seq=ident, result=data))
            except Exception as exc:
                if os.environ.get("PIAO_TEST"):
                    traceback.print_exc(file=sys.stderr)
                send(dict(seq=ident, error=friendly(exc)))
    finally:
        lib.close()


if __name__ == "__main__":
    run()
