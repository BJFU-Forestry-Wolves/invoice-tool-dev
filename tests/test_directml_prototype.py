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
