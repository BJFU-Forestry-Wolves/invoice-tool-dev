"""Local-only Web smoke server. SQLite and an explicit worker replace deployment services."""
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import threading

import uvicorn
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platform_app.api import create_app
from platform_app.config import Settings
from platform_app.store import Store
from platform_app.tasks import execute
from order_date.model_manager import DEFAULT_MANIFEST, inspect_models


def serve(root, model_source, secret):
    runtime = root / "runtime"
    runtime.mkdir()
    os.environ["INVOICE_DATA_ROOT"] = str(runtime)
    os.environ["INVOICE_MODE"] = "server"
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "1"
    database = f"sqlite:///{(runtime / 'platform.sqlite3').as_posix()}"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    settings = Settings(runtime, database, mode="server", origin=origin)
    # Explicitly use test infrastructure while running the actual server-mode routes
    # and task implementation. No PostgreSQL, Redis or HTTPS deployment is emulated.
    Settings.environment = classmethod(lambda cls: settings)
    settings.initialize()
    assert inspect_models(model_source).ready, "Provide verified Paddle models"
    for model in json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))["models"]:
        name = model["name"]
        source = model_source / name
        if not source.is_dir():
            source = model_source / "official_models" / name
        shutil.copytree(source, settings.model_target / name)
    assert inspect_models(settings.model_target).ready

    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc"), 55)
    image = Image.new("RGB", (1320, 620), "white")
    draw = ImageDraw.Draw(image)
    lines = ["电子发票（普通发票）（合成）", "发票号码 12020801234567890123",
             "开票日期 2026年12月16日", "办公用品", "价税合计（小写） 123.45"]
    for index, line in enumerate(lines):
        draw.text((45, 36 + 83 * index), line, font=font, fill="#181818")
    image.save(root / "synthetic-invoice.png")

    store = Store(database)
    store.initialize()
    store.account("synthetic-web", secret)
    stop = threading.Event()

    def work():
        while not stop.wait(0.1):
            for identity in store.pending("queued"):
                execute(identity)

    worker = threading.Thread(target=work, daemon=True)
    app = create_app(settings, dispatch=False)
    worker.start()
    try:
        print(json.dumps({"origin": origin}), flush=True)
        uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False)).run(sockets=[sock])
    finally:
        stop.set()
        worker.join(timeout=10)
        store.engine.dispose()


def verify(root):
    from io import BytesIO
    from zipfile import ZipFile
    from openpyxl import load_workbook
    from hashlib import sha256

    with ZipFile(root / "invoice-results.zip") as archive:
        assert archive.testzip() is None
        members = archive.namelist()
        documents = json.loads(archive.read("复核工作区.json"))["documents"]
        assert len(documents) == 1
        document = documents[0]
        assert document["kind"] == "invoice"
        assert document["reviewed"]
        assert document["detected"]["invoice_amount"] == "123.45"
        assert document["overrides"]["invoice_amount"] == "124.45"
        workbooks = [name for name in members if name.endswith(".xlsx")]
        assert workbooks
        cells = []
        for name in workbooks:
            workbook = load_workbook(BytesIO(archive.read(name)), read_only=True)
            try:
                cells.extend(value for sheet in workbook for row in sheet.values for value in row)
            finally:
                workbook.close()
        assert any(str(value) == "124.45" for value in cells), "Corrected amount missing from workbook"
        source_hash = sha256((root / "synthetic-invoice.png").read_bytes()).hexdigest()
        assert document["file_hash"] == source_hash
        matching = [name for name in members if name.endswith(".png")
                    and sha256(archive.read(name)).hexdigest() == source_hash]
        assert matching, "Organized original bytes missing from archive"
        print(json.dumps({"workbooks": len(workbooks), "verified_documents": len(documents)}))


if __name__ == "__main__":
    root = Path(sys.argv[2]).resolve()
    if sys.argv[1] == "serve":
        serve(root, Path(sys.argv[3]).resolve(), sys.stdin.readline().strip())
    elif sys.argv[1] == "verify":
        verify(root)
    else:
        raise ValueError("Expected serve or verify")
