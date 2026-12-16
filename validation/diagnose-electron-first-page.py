"""Measure a single uncached page through the frozen desktop API with shared model files."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time
from urllib.request import Request, urlopen

import psutil
from PIL import Image, ImageDraw, ImageFont


def api(root, programs, models, fixture):
    token = secrets.token_hex(32)
    env = dict(os.environ, INVOICE_DATA_ROOT=str(root), INVOICE_MODE="desktop",
               INVOICE_DESKTOP_TOKEN=token, INVOICE_BUNDLED_MODELS=str(models),
               INVOICE_SHARED_MODELS=str(models))
    for name in ("PYTHONHOME", "PYTHONPATH", "INVOICE_DATABASE_URL", "INVOICE_MODELS_DIR",
                 "INVOICE_GPU_RUNTIME_ROOT", "INVOICE_GPU_SELECTION", "INVOICE_MANAGED_GPU_ROOT"):
        env.pop(name, None)
    process = subprocess.Popen([str(programs / "resources/platform_backend/platform_backend.exe"), "serve", "--port", "0"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    base = None
    def call(route, data=None):
        headers = {"Authorization":"Bearer "+token}
        payload = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(data).encode()
        with urlopen(Request(base+route, data=payload, headers=headers), timeout=10) as response:
            return response.read()
    start = time.perf_counter()
    try:
        # A timeout on readline also bounds a frozen backend that fails before binding.
        line = []
        reader = threading.Thread(target=lambda:line.append(process.stdout.readline()), daemon=True)
        reader.start()
        reader.join(45)
        if not line or not line[0]:
            raise RuntimeError("Frozen backend did not announce a port")
        port = json.loads(line[0])["port"]
        base = f"http://127.0.0.1:{port}/api/v1"
        created = json.loads(call("/workspaces", {"name": "合成首张复核"}))
        route = "/workspaces/" + created["id"]
        boot = time.perf_counter() - start
        call(route+"/local-import", {"revision":0,"path":str(fixture)})
        revision = json.loads(call(route))["revision"]
        started = time.perf_counter()
        job = json.loads(call(route+"/tasks", {"operation":"scan","request_key":"first-page","revision":revision,
                                             "args":{"device":"cpu","force":True}}))
        modules = set()
        server_pid = psutil.Process(process.pid)
        while time.perf_counter()-started < 90:
            task = json.loads(call("/tasks/"+job["id"]))
            if task["status"] != "running" and task["status"] != "queued":
                break
            if not modules and task["progress"].get("stage") == "ocr_inference":
                for worker in server_pid.children():
                    try:
                        loaded = {Path(item.path).name.lower() for item in worker.memory_maps() if item.path}
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                    if "libpaddle.pyd" in loaded:
                        modules = {file for file in loaded if file.endswith((".dll",".pyd"))}
            time.sleep(.1)
        assert task["status"] == "completed", task["error"]
        progress = task["progress"]
        assert progress["actual_device"] == "cpu" and progress["new_ocr"] == 1
        return {"backend_ready_seconds":boot,"elapsed_seconds":time.perf_counter()-started,
                "page_seconds":progress["avg_page_seconds"],"modules":sorted(modules)}
    finally:
        if base is not None:
            try:
                call("/desktop/shutdown", {})
            except OSError:
                pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before",type=Path)
    parser.add_argument("after",type=Path)
    parser.add_argument("control",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--long", action="store_true")
    args=parser.parse_args()
    packages = {k:getattr(args,k).resolve(strict=True) for k in ("before","after","control")}
    models = packages["before"] / "resources/cpu-models"
    with tempfile.TemporaryDirectory(prefix="invoice-028-first-") as temporary:
        root=Path(temporary).resolve()
        assert root.parent==Path(tempfile.gettempdir()).resolve()
        pages=root/"synthetic"
        pages.mkdir()
        fonts=Path(os.environ["WINDIR"])/"Fonts"
        font=ImageFont.truetype(str(next(fonts/n for n in ("msyh.ttc","simhei.ttf","simsun.ttc") if (fonts/n).is_file())),60)
        image=Image.new("RGB",(1000,180),"white")
        ImageDraw.Draw(image).text((35,45),"合成票据  实付金额 123.45",fill="black",font=font)
        if args.long:
            order = Image.new("RGB", image.size, "white")
            ImageDraw.Draw(order).text((35,45), "合成订单  实付 123.45", fill="black", font=font)
            tall = Image.new("RGB", (image.width, image.height * 4), "white")
            for index in range(4):
                tall.paste(image if index % 2 else order, (0,image.height*index))
            image = tall
        image.save(pages/"synthetic.png")
        fixed=list(packages)
        data=[]
        for number in range(args.rounds):
            order=fixed[number % len(fixed):]+fixed[:number % len(fixed)]
            rows={"order":order}
            for key in order:
                rows[key]=api(root/(key+"-"+str(number)),packages[key],models,pages)
                print(number+1,key,{k:v for k,v in rows[key].items() if k!="modules"},flush=True)
            data.append(rows)
            args.output.write_text(json.dumps(data,indent=2),encoding="utf-8")
