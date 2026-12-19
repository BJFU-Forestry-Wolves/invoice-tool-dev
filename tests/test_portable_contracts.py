"""Portable contracts independent of desktop clients and OCR installations."""

from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import pytest

from invoice_core.contracts import FieldValue, InvoiceRecord, SourceDocument
from invoice_core.errors import CoreError
from invoice_core.protocol import Session
from invoice_core.storage import MemoryStore
from invoice_core.tasks import TaskContext, TaskProgress


def _record(key="example", revision=1):
    source = SourceDocument(key, "example.pdf", "a" * 64)
    return InvoiceRecord(source, {"amount": FieldValue("12.34")}, revision)


def test_manual_clear_survives_recognition_update():
    detected = FieldValue("12.34", evidence=("page 1",))
    cleared = replace(detected, override="")
    rescanned = replace(cleared, detected="99.99")

    assert detected.value == "12.34"
    assert rescanned.value == ""
    assert rescanned.detected == "99.99"
    assert rescanned.evidence == ("page 1",)
    assert replace(rescanned, override=None).value == "99.99"


def test_storage_compare_and_swap():
    original = _record()
    store = MemoryStore()
    store.save(original, expected_revision=0)
    edited = replace(original, revision=2, fields={"amount": FieldValue("12.34", "2.00")})
    store.save(edited, expected_revision=1)

    with pytest.raises(CoreError) as stale:
        store.save(replace(original, revision=2), expected_revision=1)
    assert stale.value.code == "CONFLICT"
    with pytest.raises(CoreError) as invalid:
        store.save(replace(edited, revision=4), expected_revision=2)
    assert invalid.value.code == "CONFLICT"
    assert store.get("example") == edited


def test_storage_rolls_back_all_changes():
    original = _record()
    store = MemoryStore([original])
    edited = replace(original, revision=2, fields={"amount": FieldValue("12.34", "")})

    with pytest.raises(RuntimeError, match="rollback"):
        with store.transaction():
            store.save(edited, expected_revision=1)
            store.save(_record("new"), expected_revision=0)
            raise RuntimeError("rollback")

    assert store.get("example") == original
    with pytest.raises(CoreError) as missing:
        store.get("new")
    assert missing.value.code == "NOT_FOUND"

    with store.transaction():
        store.save(edited, expected_revision=1)
        store.save(_record("new"), expected_revision=0)

    assert store.get("example") == edited
    assert store.get("new") == _record("new")


def test_storage_isolates_mutable_fields():
    original = _record()
    store = MemoryStore()
    store.save(original, expected_revision=0)
    original.fields.clear()
    loaded = store.get("example")
    loaded.fields.clear()
    assert store.get("example") == _record()


def test_task_context_reports_until_cancelled():
    cancelled = Event()
    progress = []
    context = TaskContext(on_progress=progress.append, cancelled=cancelled.is_set)
    context.report("recognize", 1, 2)
    cancelled.set()

    with pytest.raises(CoreError) as stopped:
        context.report("recognize", 2, 2)
    assert stopped.value.code == "CANCELLED"
    assert progress == [TaskProgress("recognize", 1, 2)]


def test_contracts_import_without_third_party_packages():
    root = Path(__file__).resolve().parents[1]
    script = (
        "import sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "from invoice_core import contracts, errors, storage, tasks, protocol; "
        "assert contracts.API_VERSION == 1; "
        "assert not any(name.split('.')[0] in "
        "{'standalone', 'studio', 'order_date', 'platform_app', 'tkinter'} "
        "for name in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script, str(root)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


def _message(method="example.run", payload=None, seq=1, task_id="example", version=1):
    return {
        "v": version,
        "seq": seq,
        "task_id": task_id,
        "method": method,
        "payload": {} if payload is None else payload,
    }


def test_protocol_success_progress_and_replay():
    calls = []

    def handler(payload, context):
        calls.append(payload)
        context.report("recognize", 1, 1)
        return {"value": payload["value"]}

    session = Session({"example.run": handler})
    progress = []
    result = session.handle(_message(payload={"value": 42, "option": True}), progress.append)
    assert result == {
        "v": 1,
        "seq": 1,
        "task_id": "example",
        "result": {"value": 42},
    }
    assert progress == [{
        "v": 1,
        "seq": 1,
        "task_id": "example",
        "progress": {"stage": "recognize", "current": 1, "total": 1},
    }]

    # Replay uses the new sequence, and JSON object key ordering is insignificant.
    replay = session.handle(
        _message(payload={"option": True, "value": 42}, seq=2), progress.append
    )
    assert replay == {**result, "seq": 2}
    assert len(calls) == 1
    assert len(progress) == 1

    # A caller changing its response cannot corrupt the completed-task cache.
    result["result"]["value"] = 99
    next_replay = session.handle(_message(payload={"value": 42, "option": True}, seq=3), progress.append)
    assert next_replay["result"] == {"value": 42}


def test_protocol_conflicting_replay_is_rejected():
    calls = []

    def handler(payload, _context):
        calls.append(payload)
        return payload

    session = Session({"example.run": handler, "example.other": handler})
    session.handle(_message(payload={"value": 1}), lambda _progress: None)
    for changed in (
        _message(payload={"value": 2}, seq=2),
        _message(method="example.other", payload={"value": 1}, seq=3),
    ):
        response = session.handle(changed, lambda _progress: None)
        assert response["code"] == "CONFLICT"
        assert response["seq"] == changed["seq"]
        assert response["task_id"] == changed["task_id"]
        assert "result" not in response

    assert calls == [{"value": 1}]


def test_protocol_structured_error_and_replay():
    calls = []

    def handler(_payload, _context):
        calls.append(True)
        raise CoreError("UNAVAILABLE", "Engine unavailable", retryable=True)

    session = Session({"example.run": handler})
    first = session.handle(_message(), lambda _progress: None)
    assert first == {
        "v": 1,
        "seq": 1,
        "task_id": "example",
        "code": "UNAVAILABLE",
        "error": "Engine unavailable",
        "retryable": True,
    }
    assert session.handle(_message(seq=2), lambda _progress: None) == {**first, "seq": 2}
    assert calls == [True]


def test_protocol_unexpected_error_hides_internal_details():
    def handler(_payload, _context):
        raise RuntimeError("private implementation detail")

    response = Session({"example.run": handler}).handle(_message(), lambda _progress: None)
    assert response["code"] == "INTERNAL"
    assert response["retryable"] is False
    assert "private implementation detail" not in response["error"]
    assert "result" not in response


def test_protocol_rejects_unknown_method_and_version():
    calls = []

    def handler(_payload, _context):
        calls.append(True)
        return {}

    session = Session({"example.run": handler})
    for request, code in (
        (_message(version=99), "VERSION"),
        (_message(method="unknown"), "METHOD_NOT_FOUND"),
    ):
        response = session.handle(request, lambda _progress: None)
        assert response["code"] == code
        assert response["seq"] == request["seq"]
        assert response["task_id"] == request["task_id"]
        assert "result" not in response

    assert calls == []
    assert session.handle(_message(), lambda _progress: None)["result"] == {}


def test_protocol_cancels_running_task():
    started = Event()
    proceed = Event()
    responses = []

    def handler(_payload, context):
        started.set()
        if not proceed.wait(5):
            raise RuntimeError("test did not release handler")
        context.checkpoint()
        return {}

    session = Session({"example.run": handler})
    worker = Thread(target=lambda: responses.append(
        session.handle(_message(), lambda _progress: None)
    ))
    worker.start()

    try:
        assert started.wait(5)
        active = session.handle(
            _message("task.status", {"target": "example"}, seq=2, task_id="status"),
            lambda _progress: None,
        )
        assert active["result"]["status"] == "running"
        repeated = session.handle(_message(seq=3), lambda _progress: None)
        assert repeated["code"] == "CONFLICT"
        cancel = session.handle(
            _message("task.cancel", {"target": "example"}, seq=4, task_id="cancel"),
            lambda _progress: None,
        )
        assert cancel["result"]["accepted"] is True
    finally:
        proceed.set()
        worker.join(5)

    assert not worker.is_alive()
    assert responses[0]["code"] == "CANCELLED"
    final = session.handle(
        _message("task.status", {"target": "example"}, seq=5, task_id="final-status"),
        lambda _progress: None,
    )
    assert final["result"]["status"] == "cancelled"
