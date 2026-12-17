from types import SimpleNamespace

from scripts.directml_cli import select_device
from scripts.directml_devices import CPU, Device


RTX = Device("rtx", "RTX", 0, 4318, 8_000_000_000, True)
AMD = Device("amd", "Radeon", 1, 4098, 512_000_000, True)


class Engine:
    def __init__(self, text, timings):
        self.text = text
        self.timings = timings

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def self_test(self, path):
        if self.text is None:
            raise RuntimeError("GPU failed")
        return [SimpleNamespace(blocks=[SimpleNamespace(text=self.text)])]

    def benchmark(self, paths):
        return [{"seconds": value, "text": [[self.text]]}
                for value in self.timings]


def test_auto_chooses_fastest_correct_adapter():
    engines = {CPU: Engine("合成订单", [1.0, 1.1, 0.9]),
               RTX: Engine("合成订单", [0.25, 0.3, 0.35]),
               AMD: Engine("合成订单", [1.4, 1.5, 1.6])}

    chosen, measurements, faults = select_device([CPU, AMD, RTX], engines.__getitem__, None)

    assert chosen == RTX
    assert measurements == {"cpu": 1, "rtx": 0.3, "amd": 1.5}
    assert faults == {}


def test_auto_keeps_cpu_on_device_error_or_text_mismatch():
    engines = {CPU: Engine("123.45", [1.0] * 3), RTX: Engine(None, []),
               AMD: Engine("123.46", [0.1] * 3)}

    chosen, measurements, faults = select_device([CPU, AMD, RTX], engines.__getitem__, None)

    assert chosen == CPU
    assert measurements == {"cpu": 1}
    assert set(faults) == {"rtx", "amd"}


def test_auto_retry_preserves_completed_documents(tmp_path, monkeypatch):
    import json
    import sys

    from order_date.models import OCRPage
    from scripts import directml_cli

    files = [tmp_path / name for name in ("first.png", "second.png", "last.png")]
    for path in files:
        path.touch()
    output = tmp_path / "result.json"
    calls = []

    class PredictingEngine(Engine):
        def __init__(self, device):
            super().__init__("合成订单", [1] * 3)
            self.device = device

        def predict(self, path):
            calls.append((self.device.id, path.name))
            if self.device == RTX and path.name == "second.png":
                raise RuntimeError("Synthetic provider failure")
            return [OCRPage(0, ())]

        def get_runtime_info(self):
            return {"device": self.device.id}

    monkeypatch.setattr(directml_cli, "enumerate_devices", lambda: [CPU, RTX])
    monkeypatch.setattr(directml_cli, "select_device", lambda *args: (RTX, {}, {}))
    monkeypatch.setattr(directml_cli, "ONNXEngine",
                        lambda model, manifest, device, **kw: PredictingEngine(device))
    monkeypatch.setattr(sys, "argv", ["test", "--device", "auto", "--calibration", str(files[0]),
                                      "--output", str(output), *map(str, files)])

    directml_cli.main()

    result = json.loads(output.read_text(encoding="utf-8"))
    assert calls == [("rtx", "first.png"), ("rtx", "second.png"), ("cpu", "second.png"), ("cpu", "last.png")]
    assert [item["device"] for item in result["documents"]] == ["rtx", "cpu", "cpu"]
    assert result["runtime"]["device"] == "cpu"
    assert result["diagnostics"] == {"rtx": "Execution failed: RuntimeError"}


def test_same_model_adapters_benchmarked_separately():
    from dataclasses import replace

    second = replace(RTX, id="second", index=2)
    engines = {CPU: Engine("ok", [1] * 3), RTX: Engine(None, []), second: Engine("ok", [0.4] * 3)}
    chosen, _, faults = select_device([CPU, RTX, second], engines.__getitem__, None)
    assert chosen == second
    assert set(faults) == {"rtx"}


def test_pdf_fallback_resumes_after_delivered_pages(tmp_path):
    import pytest
    from order_date.models import OCRPage
    from scripts.directml_cli import predict_document

    calls = []

    def predict(path, start_page, on_page):
        calls.append(start_page)
        page = OCRPage(start_page, ())
        on_page(page)
        if not start_page:
            raise RuntimeError("device lost")
        return (page,)

    engine = SimpleNamespace(predict=predict)
    completed = []
    path = tmp_path / "test.PDF"
    with pytest.raises(RuntimeError, match="device lost"):
        predict_document(engine, path, completed)
    assert [p.page_index for p in predict_document(engine, path, completed)] == [0, 1]
    assert calls == [0, 1]


def test_geometry_reports_frame_and_polygon_changes():
    from validation.directml_compare import geometry_details

    before = {"rotation": 0, "blocks": [{"polygon": [[0, 1]]}]}
    after = {"rotation": 90, "blocks": [{"polygon": [[0, 2]]}]}
    diff = geometry_details(before, after)
    assert diff["frame_changes"] == ["rotation"]
    assert diff["polygon_changes"] == [{"block": 0, "before": [[0, 1]], "after": [[0, 2]]}]


def test_trace_separates_model_calls():
    from validation.directml_probe import trace_sessions

    sessions = [SimpleNamespace(run=lambda *args: 42) for _ in range(3)]
    events = []
    trace_sessions(sessions, events)
    for session in sessions:
        assert session.run(None, {"image": SimpleNamespace(shape=(1, 3, 48, 320))}) == 42
    assert [e["model"] for e in events] == ["orientation", "detection", "recognition"]
    assert events[0]["shapes"] == [[1, 3, 48, 320]]


def test_single_case_timing_includes_cold_and_does_not_invent_p95():
    from validation.directml_timings import metrics

    report = metrics({"cold_seconds": 3, "files": {"case": {"seconds": 0.5}},
                      "warm": [[{"seconds": 0.1, "pages": 1}]]})
    assert report["startup_to_first"] == 3.5
    assert report["single_p95"] is None


def test_pci_aliases_preserve_identical_physical_boards():
    from dataclasses import replace
    from scripts.directml_devices import automatic_devices

    one = replace(RTX, pci="01:00.0")
    two = replace(RTX, id="second", index=2, pci="02:00.0")
    alias = replace(RTX, id="alias", index=3)
    assert automatic_devices([CPU, AMD, one, alias, two]) == [one, two, AMD]
