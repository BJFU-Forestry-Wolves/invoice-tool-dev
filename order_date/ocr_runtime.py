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
import re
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


def _managed():
    root = os.environ.get("INVOICE_MANAGED_GPU_ROOT")
    file = os.environ.get("INVOICE_GPU_SELECTION")
    if not root or not file:
        return None
    try:
        with Path(file).open(encoding="utf-8") as stream:
            selection = json.loads(stream.read(4097))
        slot, uuid_value = selection["slot"], selection["uuid"]
        if not re.fullmatch(r"slot-[0-9a-f-]{36}", slot) or not re.fullmatch(r"GPU-[0-9a-f-]{36}", uuid_value, re.I):
            return None
        root = Path(root).resolve()
        component = (root / slot).resolve()
        executable = component / "python/python.exe"
        if component.parent == root and executable.is_file() and (component / "app/order_date/gpu_worker.py").is_file():
            return executable, component, uuid_value
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def gpu_available():
    return bool(_managed()) or (GPU_PYTHON.is_file() and (GPU_ROOT / "order_date/gpu_worker.py").is_file())


def allow_fallback():
    try:
        policy = os.environ.get("INVOICE_GPU_POLICY")
        return not policy or json.loads(Path(policy).read_text(encoding="utf-8")).get("fallback", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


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
_wait_for_gpu = ContextVar("ocr_wait_for_gpu", default=None)
DEVICES = {"自动": "auto", "独显": "gpu:0", "CPU": "cpu"}


@contextmanager
def device_context(device="auto", wait_for_gpu=None):
    device = DEVICES.get(device, device)
    if device not in ("auto", "gpu:0", "cpu"):
        raise ValueError(f"Invalid OCR device: {device}")
    token = _device.set(device)
    runtime_token = _runtime.set(None)
    wait_token = _wait_for_gpu.set(wait_for_gpu)
    try:
        yield
    finally:
        runtime = _runtime.get()
        if runtime:
            runtime.close()
        _wait_for_gpu.reset(wait_token)
        _runtime.reset(runtime_token)
        _device.reset(token)


class GPUFault(RuntimeError):
    def __init__(self, message, oom=False, code='GPU_SELFTEST'):
        super().__init__(message)
        self.oom = oom
        self.code = 'GPU_MEMORY' if oom else code


class GPUCancelled(Exception):
    """Stop a paused forced-GPU task without treating it as a document error."""


class GPUWorker:
    def __init__(self, models, manifest, threads, batch):
        managed = _managed()
        if not managed and not (GPU_PYTHON.is_file() and (GPU_ROOT / "order_date/gpu_worker.py").is_file()):
            raise GPUFault("GPU 环境不存在，请在「识别与加速」安装组件", code="GPU_MISSING")
        python, root, device = managed or (GPU_PYTHON, GPU_ROOT, None)
        log_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "InvoiceAttachmentTool/logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / ("gpu-" + uuid.uuid4().hex + ".log")
        self.log = open(os.devnull, 'w', encoding='utf-8') if managed else self.log_path.open('w', encoding='utf-8')
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        if device:
            system = Path(os.environ.get("SystemRoot", "C:/Windows"))
            env.update(CUDA_VISIBLE_DEVICES=device, PATH=os.pathsep.join(map(str,(python.parent,system/"System32",system))),
                       DISABLE_MODEL_SOURCE_CHECK="True")
            for name in tuple(env):
                if name.upper() == "VIRTUAL_ENV" or name.upper().startswith("CUDA_PATH"):
                    env.pop(name, None)
        try:
            with gpu_subprocess_environment():
                self.process = subprocess.Popen([str(python), "-B", "-u", "-m", "order_date.gpu_worker"],
                                                cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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

    def request(self, op, on_page=None, **args):
        request_id = uuid.uuid4().hex
        try:
            self.process.stdin.write(json.dumps(dict(version=1, id=request_id, op=op, **args), ensure_ascii=False)+"\n")
            self.process.stdin.flush()
            while True:
                line = self.events.get(timeout=600)
                if line is None:
                    raise GPUFault('GPU 工作进程退出', code='GPU_PROCESS')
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
                elif response['kind'] == 'page' and on_page:
                    on_page(_page_from_json(json.dumps(response['page'])))
                elif response["kind"] == "error":
                    if response["gpu_fault"]:
                        raise GPUFault(response["message"], response.get("oom", False))
                    raise ValueError(response["message"])
                else:
                    return response
        except (BrokenPipeError, OSError, queue.Empty, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise GPUFault('GPU 工作进程通信失败', code='GPU_PROCESS') from exc

    def predict(self, path, start_page=0):
        self.completed = []
        def store(page):
            if page.page_index != start_page + len(self.completed):
                raise GPUFault("GPU 页面进度异常", code="GPU_PROCESS")
            self.completed.append(page)
        result = self.request("predict", on_page=store, path=str(path), checkpoints=True, start_page=start_page)
        if result.get("checkpointed"):
            return tuple(self.completed)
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
        self.restarted = False
        self.cpu_fallback = device == "cpu"
        self.runtime_info = {}
        self.artifact_fingerprint = None
        atexit.register(self.close)

    @property
    def fingerprint(self):
        return engine_fingerprint(self.manifest)

    def close(self):
        self._close_worker()
        atexit.unregister(self.close)

    def _close_worker(self):
        if self.worker:
            self.worker.close()
            self.worker = None

    def predict(self, path):
        completed = []
        while not self.cpu_fallback:
            try:
                if self.worker is None:
                    emit_progress("model_init", 0, 0, "正在初始化独显 OCR", requested_device=self.device)
                    self.worker = GPUWorker(self.models, self.manifest, self.threads, self.batch)
                self.runtime_info = dict(self.worker.info, recognition_batch_size=self.batch)
                emit_progress("ocr_device", actual_device=self.runtime_info["name"], device_id="gpu:0")
                pages = self.worker.predict(path, len(completed)) if completed else self.worker.predict(path)
                self.artifact_fingerprint = "gpu-" + hashlib.sha256(json.dumps(self.runtime_info, sort_keys=True).encode()).hexdigest()
                return (*completed, *pages)
            except GPUFault as error:
                completed.extend(getattr(self.worker, 'completed', ()))
                self._close_worker()
                if error.oom and self.batch > 1:
                    self.batch //= 2
                    emit_progress("ocr_retry", current_file=path.name, gpu_code=error.code, batch=self.batch)
                    continue
                if error.code == 'GPU_PROCESS' and not self.restarted:
                    self.restarted = True
                    emit_progress("ocr_retry", gpu_code=error.code, batch=self.batch)
                    continue
                if self.device == "gpu:0":
                    wait_for_gpu = _wait_for_gpu.get()
                    if wait_for_gpu is None:
                        raise
                    wait_for_gpu(error)
                    self.restarted = False
                    continue
                if not allow_fallback() and error.code != "GPU_MISSING":
                    raise
                self.cpu_fallback = True
                emit_progress("ocr_fallback", current_file=path.name, actual_device="CPU", gpu_code=error.code)
        self.runtime_info = dict(device="cpu", precision="fp32", engine="paddle_static")
        self.artifact_fingerprint = None
        emit_progress("ocr_device", actual_device="CPU", requested_device=self.device)
        cpu = PaddleOCREngine.get_shared(self.models, self.manifest, self.threads)
        if completed:
            return (*completed, *cpu.predict(path, start_page=len(completed)))
        return cpu.predict(path)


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
