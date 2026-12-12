import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pypdfium2 as pdfium
from openpyxl import load_workbook


@contextmanager
def worker(app, home):
    proc = subprocess.Popen(
        [str(app), str(home)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        env=dict(os.environ, PYTHONUTF8="1"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def receive():
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError(f"Engine quit: {proc.poll()}")
        return json.loads(line)

    def call(op, **kw):
        print(
            json.dumps(dict(method=op, seq=1, payload=kw), ensure_ascii=False),
            file=proc.stdin,
            flush=True,
        )
        while True:
            r = receive()
            if "progress" in r:
                continue
            if "error" in r:
                raise ValueError(r["error"])
            return r["result"]

    try:
        assert receive()["ready"]
        yield call
    finally:
        proc.stdin.close()
        proc.wait(15)
        proc.stdout.close()


def test(exe, source, tmp):
    home = tmp / "本地票夹"
    download = tmp / "导出测试"
    image = tmp / "票据 图像.png"
    with pdfium.PdfDocument(source) as pdf:
        page = pdf[0]
        bmp = page.render(scale=2.8)
        bmp.to_pil().save(image)
        bmp.close()
        page.close()
    with worker(exe, home) as api:
        assert not api("list")
        a = api("add", path=str(source))["id"]
        assert api("add", path=str(source))["duplicate"]
        b = api("add", path=str(image))["id"]
        assert api("list")[0]["state"] == "pending"
        results = []
        for i in (a, b):
            v = api("read", id=i)
            print(v["method"], v["duration"], v["state"], v["issues"], flush=True)
            assert v["state"] in ("ready", "review"), v["issues"]
            results.append(v["fields"])
            assert api("preview", id=i)["image"].startswith("data:image/jpeg;base64,")
        assert (
            results[0]["amount"] and results[0]["date"] and results[0]["number"] and results[0]["seller"]
        )
        for f in ["number", "date", "amount", "seller", "purpose", "type", "buyer"]:
            print(f, "matched" if results[0][f] == results[1][f] else "DIFF")
        for f in ["number", "date", "amount", "seller", "buyer", "purpose", "type"]:
            assert results[0][f] == results[1][f], f
        assert not download.exists() and not list(home.rglob("*.xlsx"))
        api("save", id=b, fields={"purpose": "核验过的测试用途"})
        api("archive", ids=[a], archive=True)
    with worker(exe, home) as api:
        assert len(api("list")) == 2 and api("detail", id=b)["fields"]["purpose"] == "核验过的测试用途"
        api("archive", ids=[a], archive=False)
        try:
            api("export", ids=[a, b], destination=str(download))
        except ValueError as e:
            assert "相同票号" in str(e)
        else:
            raise AssertionError("Duplicate number exported")
        r = api("export", ids=[a], destination=str(download))
        p = Path(r["path"])
        w = load_workbook(p / "报销顺序表.xlsx")
        rows = list(w.active.values)
        assert (
            len(rows) == 2
            and len(rows[0]) == 7
            and rows[1][6] == results[0]["number"][-4:]
            and rows[1][4] == None
        )
        assert (p / "summary.csv").is_file()
        assert next(p.rglob("*.pdf")).read_bytes() == source.read_bytes()
        assert not list(p.rglob("*.json"))
        r = api("export", ids=[b], destination=str(download), copies=False, extended=True)
        p2 = Path(r["path"])
        assert p != p2 and len(list(p2.iterdir())) == 1
        rows = list(load_workbook(p2 / "报销顺序表.xlsx").active.values)
        assert len(rows[0]) == 9 and rows[1][-1] == results[0]["number"]
        assert len(api("history")) == 2
        bad = tmp / "损坏.pdf"
        bad.write_bytes(b"broken")
        i = api("add", path=str(bad))["id"]
        assert api("read", id=i)["state"] == "failed"
        print(
            "PASS offline PDF, OCR, duplicate, preview, persist, manual edits, selective export, workbook, history, invalid file"
        )


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    base = root / "build/studio/tmp"
    base.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=base) as t:
        test(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(t))
