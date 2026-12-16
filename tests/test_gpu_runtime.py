from pathlib import Path
from types import SimpleNamespace

import pytest

from order_date import ocr_runtime as runtime
from order_date.cache_db import OCRCache
from order_date.models import SourceFile, OCRPage, OCRTextBlock
from order_date.pipeline import process_sources
from task_progress import TaskProgress, progress_context


def pages(text="123.45"):
    return (OCRPage(0, (OCRTextBlock(text, text, .99, ((0, 0), (10, 0), (10, 5), (0, 5)), 0),)),)


@pytest.fixture
def cpu(monkeypatch):
    calls = []
    monkeypatch.setattr(runtime.PaddleOCREngine, "get_shared", lambda *_: SimpleNamespace(
        predict=lambda path: calls.append(path) or pages("CPU")))
    return calls


def test_auto_missing_environment_falls_back_once_and_explicit_does_not(tmp_path, monkeypatch, cpu):
    monkeypatch.setattr(runtime, "GPU_PYTHON", tmp_path / "missing.exe")
    events = []
    with progress_context(TaskProgress(events.append)), runtime.device_context("auto"):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        assert engine.predict(tmp_path / "a")[0].blocks[0].text == "CPU"
        engine.predict(tmp_path / "b")
    assert len(cpu) == 2
    assert len([e for e in events if e["stage"] == "ocr_fallback"]) == 1
    with runtime.device_context("gpu:0"):
        with pytest.raises(runtime.GPUFault, match="环境不存在"):
            runtime.build_runtime(tmp_path, tmp_path, 4).predict(tmp_path / "a")
    assert len(cpu) == 2


@pytest.mark.parametrize("device", ["auto", "gpu:0"])
def test_oom_reduces_batch_and_reuses_model(tmp_path, monkeypatch, cpu, device):
    batches, closed = [], []
    class Worker:
        info = {"device": "gpu:0", "name": "RTX test"}
        def __init__(self, *args):
            self.batch = args[-1]
            batches.append(self.batch)
        def predict(self, path):
            if self.batch > 1:
                raise runtime.GPUFault("CUDA out of memory", oom=True)
            return pages()
        def close(self): closed.append(self.batch)
    monkeypatch.setattr(runtime, "GPUWorker", Worker)
    with runtime.device_context(device):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        assert engine.predict(tmp_path / "a") == pages()
        assert engine.predict(tmp_path / "b") == pages()
        assert engine.artifact_fingerprint.startswith("gpu-")
    assert batches == [4, 2, 1]
    assert closed == [4, 2, 1]
    assert not cpu


@pytest.mark.parametrize("failure,gpu_fault", [(ValueError("bad image"), False), (runtime.GPUFault("worker exited"), True)])
def test_only_gpu_fault_triggers_auto_fallback(tmp_path, monkeypatch, cpu, failure, gpu_fault):
    class Worker:
        info = {"name": "RTX"}
        def __init__(self, *_): pass
        def predict(self, _): raise failure
        def close(self): pass
    monkeypatch.setattr(runtime, "GPUWorker", Worker)
    with runtime.device_context("auto"):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        if gpu_fault:
            engine.predict(tmp_path / "a")
            assert cpu
        else:
            with pytest.raises(ValueError): engine.predict(tmp_path / "a")
            assert not cpu


def test_gpu_artifact_keeps_cpu_cache_and_invalidates_only_derived_file(tmp_path):
    source = SourceFile("", tmp_path / "a.png", "a.png", "hash", ".png", 1, 1)
    with OCRCache(tmp_path / "cache.sqlite3") as cache:
        cache.store_success(source, "base", pages("CPU"))
        cache.connection.execute("CREATE TABLE standalone_extractions(file_hash TEXT, payload TEXT)")
        cache.connection.executemany("INSERT INTO standalone_extractions VALUES(?,?)", [("hash", "old"), ("other", "keep")])
        comparison = cache.store_runtime_success(source, "base", "gpu-profile", pages("GPU"), {"device": "gpu:0"})
        assert comparison["text_changed"]
        assert cache.get("hash", "base").pages == pages("GPU")
        assert cache.connection.execute("SELECT COUNT(*) FROM ocr_results WHERE engine_fingerprint='base'").fetchone()[0] == 1
        assert cache.artifact_fingerprint("hash", "base") == "base:gpu-profile"
        assert cache.runtime_metadata("hash", "base")["device"] == "gpu:0"
        assert cache.connection.execute("SELECT * FROM standalone_extractions").fetchall() == [("other", "keep")]


def test_cached_batch_never_initializes_gpu_and_reports_counts(tmp_path):
    source = SourceFile("", tmp_path / "a.png", "a.png", "hash", ".png", 1, 1)
    events = []
    with OCRCache(tmp_path / "cache.sqlite3") as cache, progress_context(TaskProgress(events.append)):
        cache.store_success(source, "base", pages())
        result = process_sources((source,), cache, "base", None)
    assert result[0].cache_hit
    assert events[-1]["cache_hits"] == 1
    assert events[-1]["actual_device"] == "本次无需调用 OCR"


def test_force_gpu_failure_does_not_replace_cpu_cache(tmp_path):
    source = SourceFile("", tmp_path / "a.png", "a.png", "hash", ".png", 1, 1)
    class Engine:
        device = "gpu:0"
        def predict(self, _): raise runtime.GPUFault("crash")
    with OCRCache(tmp_path / "cache.sqlite3") as cache:
        cache.store_success(source, "base", pages("CPU"))
        result = process_sources((source,), cache, "base", Engine(), force=True)
        assert result[0].status == "OCR_FAILED"
        assert cache.get("hash", "base").pages == pages("CPU")


def test_transport_restarts_once_and_resumes_from_checkpoints(tmp_path, monkeypatch, cpu):
    calls = []
    saved = pages("first")

    class Worker:
        info = {"name": "RTX test"}
        def __init__(self, *_):
            self.completed = []
        def predict(self, path, start=0):
            calls.append(start)
            if not start:
                self.completed = saved
                raise runtime.GPUFault("closed", code="GPU_PROCESS")
            return (OCRPage(1, ()),)
        def close(self):
            pass

    monkeypatch.setattr(runtime, "GPUWorker", Worker)
    with runtime.device_context("auto"):
        result = runtime.build_runtime(tmp_path, tmp_path, 4).predict(tmp_path / "test.pdf")
    assert calls == [0, 1]
    assert result == (*saved, OCRPage(1, ()))
    assert not cpu


@pytest.mark.parametrize("cancel", [False, True])
def test_forced_gpu_pause_preserves_completed_files_and_pages(tmp_path, monkeypatch, cpu, cancel):
    first = SourceFile("", tmp_path / "a.png", "a.png", "first", ".png", 1, 1)
    second = SourceFile("", tmp_path / "b.pdf", "b.pdf", "second", ".pdf", 1, 1)
    checkpoints = pages("saved page")
    calls, closed = [], []

    class Worker:
        info = {"name": "RTX test"}
        def __init__(self, *_):
            self.completed = ()
        def predict(self, path, start=0):
            calls.append((path, start))
            if path == first.path:
                return pages("first file")
            if not start:
                self.completed = checkpoints
                raise runtime.GPUFault("private diagnostic text", code="GPU_SELFTEST")
            return (OCRPage(1, ()),)
        def close(self):
            closed.append(True)

    def wait_for_gpu(error):
        assert error.code == "GPU_SELFTEST"
        assert closed == [True]
        with OCRCache(tmp_path / "cache.sqlite3") as saved:
            assert saved.get(first.file_hash, "base").pages == pages("first file")
        if cancel:
            raise runtime.GPUCancelled("TASK_CANCELLED")

    monkeypatch.setattr(runtime, "GPUWorker", Worker)
    with OCRCache(tmp_path / "cache.sqlite3") as cache, runtime.device_context("gpu:0", wait_for_gpu):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        if cancel:
            with pytest.raises(runtime.GPUCancelled):
                process_sources((first, second), cache, "base", engine, force=True)
            assert cache.get(second.file_hash, "base") is None
            assert cache.get(second.file_hash, "base:gpu-failure") is None
        else:
            result = process_sources((first, second), cache, "base", engine, force=True)
            assert result[1].pages == (*checkpoints, OCRPage(1, ()))
            assert calls == [(first.path, 0), (second.path, 0), (second.path, 1)]
        assert cache.get(first.file_hash, "base").pages == pages("first file")
    assert not cpu


def test_device_context_isolated_and_closes_worker(tmp_path):
    with runtime.device_context("cpu"):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        assert runtime.build_runtime(tmp_path, tmp_path, 4) is engine
        assert engine.device == "cpu"
        with runtime.device_context("gpu:0"):
            assert runtime.build_runtime(tmp_path, tmp_path, 4).device == "gpu:0"
        assert runtime.build_runtime(tmp_path, tmp_path, 4) is engine


@pytest.mark.parametrize("device", ["auto", "gpu:0"])
def test_exhausted_oom_falls_back_only_in_auto(tmp_path, monkeypatch, cpu, device):
    batches = []
    class Worker:
        info = {"name": "RTX"}
        def __init__(self, *args): batches.append(args[-1])
        def predict(self, _): raise runtime.GPUFault("out of memory", oom=True)
        def close(self): pass
    monkeypatch.setattr(runtime, "GPUWorker", Worker)
    with runtime.device_context(device):
        engine = runtime.build_runtime(tmp_path, tmp_path, 4)
        if device == "auto":
            assert engine.predict(tmp_path / "a") == pages("CPU")
        else:
            with pytest.raises(runtime.GPUFault): engine.predict(tmp_path / "a")
            assert not cpu
    assert batches == [4, 2, 1]


def test_worker_protocol_version_and_native_exit(monkeypatch):
    import io
    import queue
    import json
    worker = runtime.GPUWorker.__new__(runtime.GPUWorker)
    worker.process = SimpleNamespace(stdin=io.StringIO())
    worker.events = queue.Queue()
    worker.log_path = Path("gpu.log")
    monkeypatch.setattr(runtime.uuid, "uuid4", lambda: SimpleNamespace(hex="request"))
    worker.events.put(json.dumps(dict(version=2, id="request", kind="result")))
    with pytest.raises(runtime.GPUFault, match="协议不匹配"):
        worker.request("predict", path="x")
    worker.events.put(None)
    with pytest.raises(runtime.GPUFault, match="工作进程退出"):
        worker.request("predict", path="x")


def test_worker_progress_forwarding_keeps_parent_task(monkeypatch):
    import io
    import queue
    import json
    worker = runtime.GPUWorker.__new__(runtime.GPUWorker)
    worker.process = SimpleNamespace(stdin=io.StringIO())
    worker.events = queue.Queue()
    worker.info = {"name": "RTX 4060"}
    monkeypatch.setattr(runtime.uuid, "uuid4", lambda: SimpleNamespace(hex="request"))
    worker.events.put(json.dumps(dict(version=1, id="request", kind="progress", event=dict(
        stage="ocr_page", current=1, total=0, page=1, actual_device="gpu:0", task_id="child"))))
    worker.events.put(json.dumps(dict(version=1, id="request", kind="result", pages=[])))
    events = []
    reporter = TaskProgress(events.append)
    with progress_context(reporter):
        assert worker.predict(Path("x")) == ()
    assert events[0]["task_id"] == reporter.task_id
    assert events[0]["actual_device"] == "RTX 4060"


def test_runtime_stats_are_not_lost_by_progress_throttle():
    events = []
    reporter = TaskProgress(events.append)
    reporter.event(dict(stage="ocr", current=1, total=10))
    reporter.event(dict(stage="ocr", current=1, total=10, cache_hits=1, new_ocr=0))
    assert events[-1]["cache_hits"] == 1
