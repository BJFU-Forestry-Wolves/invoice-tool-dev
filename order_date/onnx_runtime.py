"""Offline desktop OCR. Isolate native sessions so driver faults cannot kill a task."""
import hashlib
import json
import multiprocessing
import os
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, replace
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import uuid4

from task_progress import emit_progress
from scripts.directml_devices import CPU, automatic_devices, enumerate_devices
from scripts.directml_engine import ONNXEngine, digest
from .ocr_engine import engine_fingerprint
from .model_manager import DEFAULT_MANIFEST


class GPUCancelled(Exception):
    pass


class GPUFault(RuntimeError):
    code = "GPU_PROCESS"
    oom = False


def devices():
    adapters = automatic_devices(enumerate_devices())
    return [CPU, *(replace(d, id=f"pci:{d.vendor:04x}:{d.pci}") if d.pci else d for d in adapters)]


def gpu_available():
    return len(devices()) > 1


def valid_device(value):
    return isinstance(value, str) and (value in ("auto", "gpu:0", "cpu") or
        bool(re.fullmatch(r"(?:dxgi:[0-9a-f]{16}|pci:[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", value)))


def _child(pipe, models, manifest, threads, device, profile):
    try:
        with ONNXEngine(models, manifest, device, threads=threads, profile=profile) as engine:
            engine.create_session()
            if device != CPU:
                import numpy as np
                classifier = engine.sessions[0]
                name = classifier.get_inputs()[0].name
                classifier.run(None, {name: np.zeros((1, 3, 224, 224), dtype=np.float32)})
            pipe.send(("ready", {} if profile else engine.get_runtime_info()))
            while True:
                path, offset = pipe.recv()
                engine.predict(path, start_page=offset, on_page=lambda page: pipe.send(("page", page)))
                pipe.send(("done", engine.get_runtime_info() if profile else None))
    except EOFError:
        pass
    except Exception as error:
        pipe.send(("error", type(error).__name__))
    finally:
        pipe.close()


class Worker:
    def __init__(self, models, manifest, threads, device, profile=False):
        self.device = device
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=_child, args=(child, models, manifest, threads, device, profile), daemon=True)
        self.process.start()
        child.close()
        try:
            kind, self.info = self.receive()
            if kind != "ready":
                raise GPUFault("Session initialization failed")
        except BaseException:
            self.close()
            raise

    def receive(self):
        if not self.pipe.poll(600):
            raise GPUFault("Session timeout")
        kind, value = self.pipe.recv()
        if kind == "error":
            raise GPUFault(value)
        return kind, value

    def predict(self, path, pages, report=False):
        self.pipe.send((path, len(pages)))
        started = perf_counter()
        while True:
            kind, page = self.receive()
            if kind == "done":
                if page is not None:
                    self.info = page
                return tuple(pages)
            if kind != "page" or page.page_index != len(pages):
                raise GPUFault("Unexpected page sequence")
            pages.append(page)
            if report:
                emit_progress("ocr_page", len(pages), 0, path.name, page=len(pages),
                              page_seconds=perf_counter()-started)
                started = perf_counter()

    def close(self):
        self.pipe.close()
        if self.process.is_alive():
            self.process.terminate()
        self.process.join(5)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
        self.process.close()


def _cache(name):
    return Path(os.environ["INVOICE_DATA_ROOT"]) / "settings" / ("onnx-" + name + ".json")


def _save(name, data):
    path = _cache(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid4().hex)
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def _read(name, key):
    try:
        data = json.loads(_cache(name).read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("key") == key:
            return data
    except (ValueError, OSError):
        pass
    return {}


def _key(models, adapters, threads):
    from importlib.metadata import version
    drivers = []
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX") as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as sub:
                            drivers.append(str(winreg.QueryValueEx(sub, "DriverVersion")[0]))
                    except OSError:
                        continue
        except OSError:
            pass
    signature = [version("onnxruntime-directml"), digest(models / "conversion.json"), threads,
                 sorted(drivers), [asdict(d) for d in adapters]]
    return hashlib.sha256(json.dumps(signature).encode()).hexdigest()


def device_report(models, refresh=False, threads=4, auto=False):
    from filelock import FileLock
    adapters = devices()
    key = _key(models, adapters, threads)
    saved = _read("benchmark", key)
    if refresh or (auto and not saved):
        with FileLock(str(_cache("benchmark")) + ".lock", timeout=300):
            saved = _read("benchmark", key)
            if refresh or not saved:
                saved = calibrate(models, adapters, threads, key)
                _save("benchmark", saved)
    return {"devices": [asdict(d) for d in adapters], **saved, **_read("last", key), "key": key}


def calibrate(models, adapters, threads, key):
    sample = models / "calibration.jpg"
    seconds, diagnostics = {}, {}
    expected = None
    for device in adapters:
        worker = None
        try:
            worker = Worker(models, DEFAULT_MANIFEST, threads, device, profile=device != CPU)
            times = []
            for attempt in range(4):
                start = perf_counter()
                pages = worker.predict(sample, [])
                elapsed = perf_counter() - start
                result = [[(b.text, b.polygon) for b in p.blocks] for p in pages]
                if not result or not result[0] or (expected is not None and result != expected):
                    raise GPUFault("Calibration mismatch")
                expected = result
                if attempt:
                    times.append(elapsed)
            if device != CPU:
                kernels = worker.info.get("kernels", {})
                if not kernels.get("DmlExecutionProvider"):
                    raise GPUFault("No DirectML kernels")
                diagnostics[device.id] = "自检算子调用次数 · DirectML {} / CPU {}".format(
                    kernels["DmlExecutionProvider"], kernels.get("CPUExecutionProvider", 0))
            seconds[device.id] = median(times)
        except Exception as error:
            if device == CPU:
                raise
            diagnostics[device.id] = "自检失败 · " + type(error).__name__
        finally:
            if worker:
                worker.close()
    return {"key": key, "selected": min(seconds, key=seconds.get),
            "seconds": seconds, "diagnostics": diagnostics}


class DeviceEngine:
    def __init__(self, models, manifest, threads, device):
        self.models, self.manifest, self.threads, self.device = models, manifest, threads, device
        self.fingerprint = engine_fingerprint(manifest)
        self.artifact_fingerprint = None
        self.runtime_info = {}
        self.worker = None
        self.selected = CPU
        self.key = None

    def close(self):
        if self.worker:
            self.worker.close()
            self.worker = None

    def start(self, device):
        emit_progress("model_init", 0, 0, requested_device=self.device)
        self.worker = Worker(self.models, self.manifest, self.threads, device)
        self.runtime_info = self.worker.info
        self.artifact_fingerprint = "ort-" + self.fingerprint + "-" + device.id
        emit_progress("ocr_device", actual_device=device.name, device_id="gpu:0" if device != CPU else "cpu")
        _save("last", {"key": self.key, "actual": device.name,
                       "provider": "DirectML + CPU" if device != CPU else "CPU"})

    def predict(self, path):
        completed = []
        if self.key is None:
            adapters = devices()
            self.key = _key(self.models, adapters, self.threads)
            choice = self.device
            if choice in ("auto", "gpu:0") and len(adapters) > 1:
                emit_progress("model_init", 0, 0, "正在检测识别设备")
                try:
                    choice = device_report(self.models, threads=self.threads, auto=True)["selected"]
                except (GPUFault, OSError, EOFError, TimeoutError):
                    choice = "cpu"
            self.selected = next((d for d in adapters if d.id == choice), CPU)
            if self.selected == CPU and choice not in ("auto", "cpu", "gpu:0"):
                emit_progress("ocr_fallback", actual_device="CPU", gpu_code="GPU_MISSING")
        try:
            if not self.worker:
                self.start(self.selected)
            emit_progress("ocr_inference", 0, 0)
            return self.worker.predict(path, completed, True)
        except (GPUFault, OSError, EOFError):
            self.close()
            if self.selected == CPU:
                raise
            self.selected = CPU
            if self.device in ("auto", "gpu:0"):
                _cache("benchmark").unlink(missing_ok=True)
            emit_progress("ocr_fallback", current_file=path.name, actual_device="CPU", gpu_code="GPU_PROCESS")
            self.start(CPU)
            if completed and path.suffix.lower() != ".pdf":
                return tuple(completed)
            return self.worker.predict(path, completed, True)


_device = ContextVar("ort_device", default="auto")
_runtime = ContextVar("ort_engine", default=None)


@contextmanager
def device_context(device="auto", wait_for_gpu=None):
    if not valid_device(device):
        raise ValueError("Invalid device")
    selected = _device.set(device)
    token = _runtime.set(None)
    try:
        yield
    finally:
        if _runtime.get():
            _runtime.get().close()
        _runtime.reset(token)
        _device.reset(selected)


def build_runtime(models, manifest, threads):
    engine = _runtime.get()
    if engine is None:
        engine = DeviceEngine(models, manifest, threads, _device.get())
        _runtime.set(engine)
    return engine
