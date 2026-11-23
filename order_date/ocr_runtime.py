"""One device boundary for full documents and region OCR; CPU stays in its original environment."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import uuid

from .cache_db import _page_from_json
from .ocr_engine import PaddleOCREngine, engine_fingerprint
from task_progress import emit_progress

ROOT = Path(__file__).resolve().parents[1]
GPU_ROOT = Path(os.environ.get("INVOICE_GPU_RUNTIME_ROOT") or ROOT).resolve()
GPU_PYTHON = GPU_ROOT / ".ocr-gpu-venv/Scripts/python.exe"


def gpu_available():
    return GPU_PYTHON.is_file() and (GPU_ROOT / "order_date/gpu_worker.py").is_file()


@contextmanager
def gpu_subprocess_environment():
    # A frozen CPU backend changes the Windows DLL search directory. The
    # external GPU interpreter needs its own Paddle/CUDA DLLs.
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        yield
        return
    import ctypes
    set_directory = ctypes.WinDLL("kernel32", use_last_error=True).SetDllDirectoryW
    set_directory.argtypes = (ctypes.c_wchar_p,)
    if not set_directory(None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        set_directory(sys._MEIPASS)


_device = ContextVar("ocr_device", default="auto")
_runtime = ContextVar("ocr_runtime", default=None)
DEVICES = {"自动": "auto", "独显": "gpu:0", "CPU": "cpu"}


@contextmanager
def device_context(device="auto"):
    device = DEVICES.get(device, device)
    if device not in ("auto", "gpu:0", "cpu"):
        raise ValueError(f"Invalid OCR device: {device}")
    token = _device.set(device)
    runtime_token = _runtime.set(None)
    try:
        yield
    finally:
        runtime = _runtime.get()
        if runtime:
            runtime.close()
        _runtime.reset(runtime_token)
        _device.reset(token)


class GPUFault(RuntimeError):
    def __init__(self, message, oom=False):
        super().__init__(message)
        self.oom = oom


class GPUWorker:
    def __init__(self, models, manifest, threads, batch):
        if not gpu_available():
            raise GPUFault("GPU 环境不存在，请先运行 setup-gpu.ps1")
        log_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "InvoiceAttachmentTool/logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / ("gpu-" + uuid.uuid4().hex + ".log")
        self.log = self.log_path.open("w", encoding="utf-8")
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        try:
            with gpu_subprocess_environment():
                self.process = subprocess.Popen([str(GPU_PYTHON), "-u", "-m", "order_date.gpu_worker"],
                                                cwd=GPU_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                stderr=self.log, text=True, encoding="utf-8", env=env,
                                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as error:
            self.log.close()
            raise GPUFault(f"无法启动 GPU 工作进程：{error}") from error
        self.events = queue.Queue()
        def read():
            try:
                for line in self.process.stdout:
                    self.events.put(line)
            finally:
                self.events.put(None)
        threading.Thread(target=read, daemon=True).start()
        try:
            self.info = self.request("init", models=str(models), manifest=str(manifest), threads=threads, batch=batch)["runtime"]
        except Exception:
            self.close()
            raise

    def request(self, op, **args):
        request_id = uuid.uuid4().hex
        try:
            self.process.stdin.write(json.dumps(dict(version=1, id=request_id, op=op, **args), ensure_ascii=False)+"\n")
            self.process.stdin.flush()
            while True:
                line = self.events.get(timeout=600)
                if line is None:
                    raise GPUFault(f"GPU 工作进程退出，日志：{self.log_path}")
                response = json.loads(line)
                if response.get("version") != 1 or response.get("id") != request_id:
                    raise GPUFault("GPU 工作进程协议不匹配")
                if response["kind"] == "progress":
                    event = response["event"]
                    if event.get("actual_device") == "gpu:0":
                        event["device_id"] = "gpu:0"
                        event["actual_device"] = self.info["name"]
                    for key in ("task_id", "task_name", "overall", "elapsed", "indeterminate"):
                        event.pop(key, None)
                    emit_progress(**event)
                elif response["kind"] == "error":
                    if response["gpu_fault"]:
                        raise GPUFault(response["message"], response.get("oom", False))
                    raise ValueError(response["message"])
                else:
                    return response
        except (BrokenPipeError, OSError, queue.Empty, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise GPUFault(f"GPU 工作进程通信失败：{exc}；日志：{self.log_path}") from exc

    def predict(self, path):
        result = self.request("predict", path=str(path))
        return tuple(_page_from_json(json.dumps(page)) for page in result["pages"])

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        for stream in (self.process.stdin, self.process.stdout, self.log):
            if stream:
                stream.close()


class DeviceEngine:
    def __init__(self, models, manifest, threads, device):
        self.models, self.manifest, self.threads, self.device = models, manifest, threads, device
        self.worker = None
        self.batch = 4
        self.cpu_fallback = device == "cpu"
        self.runtime_info = {}
        self.artifact_fingerprint = None
        atexit.register(self.close)

    @property
    def fingerprint(self):
        return engine_fingerprint(self.manifest)

    def close(self):
        if self.worker:
            self.worker.close()
            self.worker = None
        atexit.unregister(self.close)

    def predict(self, path):
        while not self.cpu_fallback:
            try:
                if self.worker is None:
                    emit_progress("model_init", 0, 0, "正在初始化独显 OCR")
                    self.worker = GPUWorker(self.models, self.manifest, self.threads, self.batch)
                self.runtime_info = dict(self.worker.info, recognition_batch_size=self.batch)
                emit_progress("ocr_device", actual_device=self.runtime_info["name"], device_id="gpu:0")
                pages = self.worker.predict(path)
                self.artifact_fingerprint = "gpu-" + hashlib.sha256(json.dumps(self.runtime_info, sort_keys=True).encode()).hexdigest()
                return pages
            except GPUFault as error:
                self.close()
                if error.oom and self.batch > 1:
                    self.batch //= 2
                    emit_progress("ocr_retry", current_file=path.name, fallback_reason=str(error), batch=self.batch)
                    continue
                if self.device == "gpu:0":
                    raise
                self.cpu_fallback = True
                emit_progress("ocr_fallback", current_file=path.name, actual_device="CPU", fallback_reason=str(error))
        self.runtime_info = dict(device="cpu", precision="fp32", engine="paddle_static")
        self.artifact_fingerprint = None
        emit_progress("ocr_device", actual_device="CPU")
        return PaddleOCREngine.get_shared(self.models, self.manifest, self.threads).predict(path)


def build_runtime(models, manifest, threads):
    current = _runtime.get()
    key = (models, manifest, threads, _device.get())
    if current is None or current.key != key:
        if current:
            current.close()
        current = DeviceEngine(*key)
        current.key = key
        _runtime.set(current)
    return current


@contextmanager
def cli_device_context(device, quiet=False):
    from task_progress import TaskProgress, progress_context, LABELS
    def display(event):
        if quiet:
            return
        if event["stage"] in ("model_init", "ocr_page", "ocr_device", "ocr_fallback", "ocr_retry") or "cache_hits" in event:
            details = [event.get("actual_device"), event.get("fallback_reason"), event.get("current_file")]
            if "cache_hits" in event:
                details.append(f"缓存 {event['cache_hits']} / 新识别 {event.get('new_ocr', 0)}")
            print(f"[{LABELS.get(event['stage'], event['stage'])}] " + " · ".join(str(v) for v in details if v), flush=True)
    reporter = TaskProgress(display, "OCR", ("scan", "model_init", "ocr", "rules", "excel", "save"))
    with device_context(device), progress_context(reporter):
        yield
