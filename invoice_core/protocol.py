from __future__ import annotations

from collections import OrderedDict
import copy
import json
import math
import threading
from dataclasses import asdict, is_dataclass
from typing import Any, Callable

from .contracts import API_VERSION
from .errors import CoreError
from .tasks import TaskContext

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)

def _is_json(v: Any) -> bool:
    if v is None or isinstance(v, (bool, str, int)):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, list):
        return all(_is_json(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _is_json(val) for k, val in v.items())
    return False

def _err(seq: int, task_id: str, error: str, code: str, retryable: bool = False) -> dict[str, Any]:
    return {"v": API_VERSION, "seq": seq, "task_id": task_id, "error": error, "code": code, "retryable": retryable}

class _ProtocolError(Exception):
    pass

def _target(payload: dict[str, Any]) -> str:
    target = payload.get("target")
    if not isinstance(target, str) or not (1 <= len(target) <= 128):
        raise _ProtocolError("Invalid target", "INVALID_REQUEST", False)
    return target

class Session:
    def __init__(self, handlers: dict[str, Callable[..., Any]] | None = None, max_completed: int = 128) -> None:
        if not _is_int(max_completed) or max_completed < 0:
            raise ValueError("max_completed must be a non-negative integer")
        self._handlers: dict[str, Callable[..., Any]] = {
            "system.capabilities": lambda _p, _c: {"version": API_VERSION, "methods": sorted(self._handlers)},
            "task.cancel": self._cancel,
            "task.status": self._status,
            **(handlers or {}),
        }
        self._max_completed = max_completed
        self._lock = threading.Lock()
        self._active: dict[str, threading.Event] = {}
        self._completed: OrderedDict[str, tuple[str, str, dict[str, Any], bool]] = OrderedDict()

    def _cancel(self, payload: dict[str, Any], _ctx: TaskContext) -> dict[str, Any]:
        target = _target(payload)
        with self._lock:
            event = self._active.get(target)
            if event is not None:
                event.set()
        return {"accepted": event is not None}

    def _status(self, payload: dict[str, Any], _ctx: TaskContext) -> dict[str, Any]:
        target = _target(payload)
        with self._lock:
            event = self._active.get(target)
            if event is not None:
                return {"target": target, "status": "running", "cancel_requested": event.is_set()}
            rec = self._completed.get(target)
        if rec is None:
            return {"target": target, "status": "unknown", "cancel_requested": False}
        _, _, final, cancelled = rec
        status = "completed" if "result" in final else ("cancelled" if cancelled else "failed")
        return {"target": target, "status": status, "cancel_requested": cancelled}

    def handle(self, message: dict[str, Any], emit: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        if not isinstance(message, dict):
            return _err(0, "", "Invalid request envelope", "INVALID_REQUEST")
        raw_seq, raw_tid = message.get("seq"), message.get("task_id")
        seq = raw_seq if _is_int(raw_seq) else 0
        tid = raw_tid if isinstance(raw_tid, str) and 1 <= len(raw_tid) <= 128 else ""
        method, payload = message.get("method"), message.get("payload")
        if not _is_int(message.get("v")) or message["v"] != API_VERSION:
            return _err(seq, tid, "Unsupported version", "VERSION")
        if not _is_int(raw_seq) or not tid:
            return _err(seq, tid, "Invalid request header", "INVALID_REQUEST")
        if not isinstance(method, str) or not method or not isinstance(payload, dict) or not _is_json(message):
            return _err(seq, tid, "Invalid method or payload", "INVALID_REQUEST")
        payload_key = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        cancel_event = threading.Event()
        with self._lock:
            if tid in self._active:
                return _err(seq, tid, "Task already active", "CONFLICT")
            cached = self._completed.get(tid)
            if cached is not None:
                if cached[0] != method or cached[1] != payload_key:
                    return _err(seq, tid, "Task ID conflict", "CONFLICT")
                self._completed.move_to_end(tid)
                return {**copy.deepcopy(cached[2]), "seq": seq}
            handler = self._handlers.get(method)
            if handler is None:
                return _err(seq, tid, "Unknown method", "METHOD_NOT_FOUND")
            self._active[tid] = cancel_event
        def on_progress(progress: Any) -> None:
            if emit is not None:
                data = asdict(progress) if is_dataclass(progress) and not isinstance(progress, type) else progress
                emit({"v": API_VERSION, "seq": seq, "task_id": tid, "progress": data})
        final: dict[str, Any] | None = None
        try:
            result = handler(copy.deepcopy(payload), TaskContext(on_progress=on_progress, cancelled=cancel_event.is_set))
            if not _is_json(result):
                final = _err(seq, tid, "Internal error", "INTERNAL")
            else:
                final = {"v": API_VERSION, "seq": seq, "task_id": tid, "result": result}
        except _ProtocolError as exc:
            final = _err(seq, tid, *exc.args)
        except CoreError as exc:
            final = _err(seq, tid, str(exc), exc.code, bool(exc.retryable))
        except Exception:
            final = _err(seq, tid, "Internal error", "INTERNAL")
        finally:
            with self._lock:
                self._active.pop(tid, None)
                if final is not None and self._max_completed > 0:
                    self._completed[tid] = (method, payload_key, copy.deepcopy(final), cancel_event.is_set())
                    while len(self._completed) > self._max_completed:
                        self._completed.popitem(last=False)
        return final
