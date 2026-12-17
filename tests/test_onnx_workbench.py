from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace


from order_date import onnx_runtime as runtime
from scripts.directml_devices import CPU, Device

GPU = Device("dxgi:abcdefab00000001", "Synthetic GPU", 0, 4318, 8000000000, True, "01:00.0")


def test_device_identifier_is_not_an_arbitrary_string(monkeypatch):
    monkeypatch.setattr(runtime, "enumerate_devices", lambda: [CPU, GPU])
    hardware = runtime.devices()[1]
    assert hardware.id == "pci:10de:01:00.0"
    assert runtime.valid_device(hardware.id)
    assert runtime.valid_device(GPU.id)
    for malformed in ("cpu/../../", "pci:10de:01:00x0", None, 1):
        assert not runtime.valid_device(malformed)


def test_device_crash_keeps_page_and_switches_remaining_documents(monkeypatch, tmp_path):
    calls = []

    class Fake:
        def __init__(self, models, manifest, threads, device):
            self.info = {"device": device.id}
            self.device = device

        def predict(self, path, pages, report):
            calls.append((self.device.id, len(pages)))
            pages.append(SimpleNamespace(page_index=len(pages)))
            if self.device != CPU:
                raise EOFError
            return tuple(pages)

        def close(self):
            pass

    monkeypatch.setenv("INVOICE_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(runtime, "Worker", Fake)
    monkeypatch.setattr(runtime, "devices", lambda: [CPU, GPU])
    monkeypatch.setattr(runtime, "_key", lambda *a: "test")
    monkeypatch.setattr(runtime, "engine_fingerprint", lambda *_: "test")
    engine = runtime.DeviceEngine(tmp_path, Path("manifest"), 4, GPU.id)
    assert [p.page_index for p in engine.predict(Path("pages.pdf"))] == [0, 1]
    engine.predict(Path("next.jpg"))
    assert calls == [(GPU.id, 0), ("cpu", 1), ("cpu", 0)]
    assert runtime._read("last", "test")["actual"] == "CPU"
    engine.close()


def test_cached_selection_invalidates_and_corrupt_json_recovers(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICE_DATA_ROOT", str(tmp_path))
    runtime._save("benchmark", {"key": "old", "selected": "cpu"})
    assert not runtime._read("benchmark", "new")
    runtime._cache("benchmark").write_text("broken")
    assert not runtime._read("benchmark", "old")


def test_calibration_rejects_changed_boxes_and_no_dml_kernels(monkeypatch, tmp_path):
    second = replace(GPU, id="other", index=1)

    class Fake:
        def __init__(self, models, manifest, threads, device, profile):
            self.device = device
            self.info = {"kernels": {"DmlExecutionProvider": int(device != second)}}

        def predict(self, path, pages):
            block = SimpleNamespace(text="Synthetic", polygon=[int(self.device == GPU)])
            return [SimpleNamespace(blocks=[block])]

        def close(self):
            pass

    monkeypatch.setattr(runtime, "Worker", Fake)
    result = runtime.calibrate(tmp_path, [CPU, GPU, second], 4, "test")
    assert result["selected"] == "cpu"
    assert set(result["seconds"]) == {"cpu"}
    assert set(result["diagnostics"]) == {GPU.id, second.id}


def test_fused_batch_preserves_every_byte_and_unusual_input():
    import pytest
    np = pytest.importorskip('numpy')
    pytest.importorskip('cv2')
    from scripts.detector_batch import install_detector_batch

    def prepare(imgs):
        return [img.astype(np.float32) * [0.023, 0.017, 0.009] for img in imgs]

    pre = dict(Normalize=prepare, ToCHW=lambda imgs: [v.transpose(2,0,1) for v in imgs],
               ToBatch=lambda imgs: [np.stack(imgs).astype(np.float32)])

    def run(images):
        return pre["ToBatch"](imgs=pre["ToCHW"](imgs=pre["Normalize"](imgs=images)))[0]

    raw = np.arange(768, dtype=np.uint8).reshape(16, 16, 3)
    cases = [[raw, raw[::-1]], [raw.astype(np.float32) + 0.5]]
    expected = [run(case).tobytes() for case in cases]
    assert install_detector_batch(pre)
    assert [run(case).tobytes() for case in cases] == expected
