"""Cross-version regression using only generated demo files and a temporary library."""
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

from smoke import worker


def verify(old_zip, engine, pdf):
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        home = base / "升级副本" / "library"
        with zipfile.ZipFile(old_zip) as z:
            for name in z.namelist():
                if name.startswith("Piaojian/InvoiceEngine/"):
                    z.extract(name, base)
        with worker(base / "Piaojian/InvoiceEngine/InvoiceEngine.exe", home) as call:
            ident = call("add", path=str(pdf.resolve()))["id"]
            assert call("read", id=ident)["state"] == "ready"
            call("save", id=ident, fields={"purpose": "旧版人工用途", "paid": "100"})
            call("save", id=ident, fields={"paid": ""})
            call("export", ids=[ident], destination=str(base / "导出"))
            before = call("detail", id=ident)
            history = call("history")
        with worker(engine, home) as call:
            result = call("review.detail", id=ident)
            assert result["fields"] == before["fields"]
            assert result["sources"]["number"] == "legacy"
            assert result["sources"]["purpose"] == "manual"
            assert result["sources"]["paid"] == "cleared"
            assert call("history") == history
            assert call("recognition.capabilities")["engines"][0]["available"]
            scan = call("recognition.run", id=ident, force=True)
            assert scan["fields"]["purpose"] == "旧版人工用途" and scan["fields"]["paid"] == ""
            detail = call("review.detail", id=ident)
            assert detail["candidates"]["amount"][0]["source"] == "ocr"
            assert call("preview", id=ident, page=0)["boxes"]["amount:0"]
            other = call("add", path=str(pdf.with_name("demo3.pdf").resolve()))["id"]
            call("recognition.run", id=other)
            r = call("review.detail", id=other)
            idx = next(i for i,c in enumerate(r["candidates"]["number"]) if c["page"] == 1)
            assert call("preview", id=other, page=1)["boxes"]["number:"+str(idx)]
        backup, = home.glob("library-before-*.sqlite3")
        db = sqlite3.connect(backup)
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM records").fetchone()[0] == 1
        db.close()
        print("Upgrade, backup, history, manual edits, OCR evidence and multi-page PDF passed.")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
