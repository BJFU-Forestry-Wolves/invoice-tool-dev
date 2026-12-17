"""Exercise the shipped workspace backend without displaying any windows."""
import argparse
import json
from io import BytesIO
import zipfile
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

import httpx


def check(resources, fixtures, device, baseline=None):
    with tempfile.TemporaryDirectory(prefix="invoice-ort-smoke-") as tmp:
        token = secrets.token_hex(32)
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("INVOICE_", "CUDA", "PYTHON", "VIRTUAL_ENV"))}
        system = Path(os.environ["SystemRoot"])
        env.update(INVOICE_DATA_ROOT=tmp, INVOICE_MODE="desktop", INVOICE_DESKTOP_TOKEN=token,
                   INVOICE_BUNDLED_MODELS=str(resources/"ocr-models"), INVOICE_OCR_BACKEND="onnx",
                   PATH=os.pathsep.join(map(str, (system/"System32", system))), PYTHONUTF8="1")
        exe = resources/"platform_backend/platform_backend.exe"
        server = subprocess.Popen([exe, "serve", "--port", "0"], cwd=exe.parent, env=env,
                                  stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            port = json.loads(server.stdout.readline())["port"]
            with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False,
                              headers={"Authorization":"Bearer "+token}, timeout=300) as client:
                models = client.get("models").raise_for_status().json()
                assert models["ready"] and models["embedded"], models
                print("devices", models["devices"], flush=True)
                ws = client.post("workspaces", json={"name":"Synthetic"}).raise_for_status().json()
                root = "workspaces/"+ws["id"]
                files = [("files",(p.name,p.read_bytes())) for p in sorted(fixtures.iterdir())
                         if p.suffix.lower() in {".png",".jpg",".jpeg",".pdf",".bmp"}]
                assert files
                client.post(root+"/files",data={"revision":"0"},files=files).raise_for_status()

                def task(op, force):
                    revision = client.get(root).raise_for_status().json()["revision"]
                    body = dict(operation=op, revision=revision, request_key=secrets.token_hex(8),
                                args={"device":device,"force":force})
                    job = client.post(root+"/tasks",json=body).raise_for_status().json()
                    for _ in range(1200):
                        job = client.get("tasks/"+job["id"]).raise_for_status().json()
                        if job["status"] not in ("queued","running"):
                            assert job["status"] == "completed",job.get("error")
                            print(op,job["progress"],flush=True)
                            return job
                        time.sleep(.25)
                    raise TimeoutError(op)

                scan = task("scan", True)
                assert scan["progress"]["new_ocr"] == len(files)
                assert not scan["progress"].get("ocr_failures")
                status = client.get("ocr/devices").raise_for_status().json()
                print(status, flush=True)
                assert status["actual"]
                if device != "auto":
                    expected = next(d["name"] for d in status["devices"] if d["id"] == device)
                    assert status["actual"] == expected, "Unexpected CPU fallback"
                if baseline:
                    import hashlib
                    command = [os.sys.executable, str(Path(__file__).with_name("ocr-light-fixtures.py")),
                               "cache", str(Path(tmp)/"workspaces"/ws["id"]/"cache.sqlite3")]
                    cached = json.loads(subprocess.check_output(command))
                    reference = json.loads(baseline.read_text("utf-8"))["files"]
                    page_count = 0
                    for name, record in reference.items():
                        digest = hashlib.sha256((fixtures/name).read_bytes()).hexdigest()
                        pages = cached[digest]["pages"]
                        for x, y in zip(record["pages"], pages, strict=True):
                            page_count += 1
                            for key in ("page_index", "rotation", "coordinate_space", "page_size"):
                                assert x[key] == y[key], (name, key)
                            for a, b in zip(x["blocks"], y["blocks"], strict=True):
                                assert a["text"] == b["text"] and a["polygon"] == b["polygon"], name
                    assert page_count > 0
                    print("Frozen text and geometry match", page_count, "pages", flush=True)
                assert task("scan", False)["progress"]["new_ocr"] == 0
                report = task("report", False)
                archive = client.get(root+"/downloads/"+report["result"]["download"]).raise_for_status()
                with zipfile.ZipFile(BytesIO(archive.content)) as bundle:
                    assert bundle.testzip() is None
                    excel = next(name for name in bundle.namelist() if name.endswith(".xlsx"))
                    with zipfile.ZipFile(BytesIO(bundle.read(excel))) as book:
                        assert "xl/workbook.xml" in book.namelist()
        finally:
            server.terminate()
            server.wait(timeout=20)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resources", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    check(args.resources.resolve(), args.fixtures.resolve(), args.device, args.baseline)
