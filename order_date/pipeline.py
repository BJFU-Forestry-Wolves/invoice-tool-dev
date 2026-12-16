from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .cache_db import OCRCache
from .file_grouper import ScanResult, scan_order_files
from .models import OCRPage, ProcessingResult, SourceFile
from .ocr_engine import engine_fingerprint


class OCREngine(Protocol):
    fingerprint: str

    def predict(self, path: Path) -> tuple[OCRPage, ...]: ...


def process_sources(
    sources: tuple[SourceFile, ...],
    cache: OCRCache,
    engine_fingerprint_value: str,
    engine: OCREngine | None,
    force: bool = False,
    on_progress: Callable[[int, int, ProcessingResult], None] | None = None,
) -> tuple[ProcessingResult, ...]:
    results: list[ProcessingResult] = []
    total = len(sources)
    from task_progress import emit_progress
    from .ocr_runtime import GPUCancelled
    emit_progress("ocr",0,total)
    hits = fresh = failures = 0
    for current, source in enumerate(sources, start=1):
        emit_progress("ocr",current-1,total,source.relative_path)
        cached = None if force else cache.get(source.file_hash, engine_fingerprint_value)
        if cached is not None:
            hits += 1
            result = ProcessingResult(
                source=source,
                status="SKIPPED_CACHE",
                pages=cached.pages,
                cache_hit=True,
                cached_status=cached.status,
                error_code=cached.error_code,
                error_message=cached.error_message,
                runtime=cache.runtime_metadata(source.file_hash, engine_fingerprint_value),
            )
            results.append(result)
            if on_progress:
                on_progress(current, total, result)
            emit_progress("ocr", current, total, source.relative_path, cache_hits=hits, new_ocr=fresh,
                          ocr_failures=failures, actual_device="本次无需调用 OCR" if fresh == 0 and current == total else None)
            continue
        if engine is None:
            raise RuntimeError("存在未缓存文件，但 OCR 引擎尚未初始化")
        try:
            fresh += 1
            pages = engine.predict(source.path)
        except GPUCancelled:
            raise
        except Exception as exc:
            error_code = "OCR_PREDICT_FAILED"
            message = f"{type(exc).__name__}: {exc}"
            failures += 1
            # GPU failures must never overwrite compatible CPU successes.
            failure_key = engine_fingerprint_value + ":gpu-failure" if getattr(engine, "device", "cpu") != "cpu" else engine_fingerprint_value
            cache.store_failure(source, failure_key, error_code, message)
            result = ProcessingResult(
                source=source,
                status="OCR_FAILED",
                error_code=error_code,
                error_message=message,
            )
            results.append(result)
        else:
            comparison = {}
            if hasattr(engine, "runtime_info"):
                comparison = cache.store_runtime_success(source, engine_fingerprint_value,
                                            engine.artifact_fingerprint, pages, engine.runtime_info)
            else:
                cache.store_success(source, engine_fingerprint_value, pages)
            result = ProcessingResult(source=source, status="OCR_SUCCEEDED", pages=pages,
                                      runtime=getattr(engine, "runtime_info", None), ocr_comparison=comparison)
            results.append(result)
        if on_progress:
            on_progress(current, total, result)
        emit_progress("ocr", current, total, source.relative_path, cache_hits=hits, new_ocr=fresh, ocr_failures=failures)
    if not sources:
        emit_progress("ocr", 0, 0, cache_hits=0, new_ocr=0, actual_device="本次无需调用 OCR")
    return tuple(results)


def scan_inputs(order_dir: Path, bx_ids: set[str] | None = None, limit: int | None = None) -> ScanResult:
    return scan_order_files(order_dir, bx_ids=bx_ids, limit=limit)


def build_engine(
    models_dir: Path,
    manifest_path: Path,
    cpu_threads: int,
) -> OCREngine:
    from .ocr_runtime import build_runtime
    return build_runtime(models_dir, manifest_path, cpu_threads)


def fingerprint_without_loading_engine(manifest_path: Path) -> str:
    return engine_fingerprint(manifest_path)
