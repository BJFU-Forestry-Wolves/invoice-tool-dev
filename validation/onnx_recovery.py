"""Interrupt only the native worker created by this synthetic test."""
import argparse
import os
from pathlib import Path
import tempfile

from order_date import onnx_runtime as ort


def main(lab):
    sample = lab / "cases/10-multi-page.pdf"
    with tempfile.TemporaryDirectory(prefix="invoice-worker-test-") as root:
        os.environ.update(INVOICE_DATA_ROOT=root, INVOICE_OCR_BACKEND="onnx")
        device = next(d for d in ort.devices() if d != ort.CPU)
        engine = ort.DeviceEngine(lab / "converted-paddle311", ort.DEFAULT_MANIFEST, 4, device.id)
        real_progress = ort.emit_progress
        completed = []
        def progress(stage, *args, **kwargs):
            if stage == "ocr_page":
                completed.append((kwargs["page"], engine.selected.name))
                if len(completed) == 1:
                    assert engine.worker.device == device
                    engine.worker.process.terminate()
                    engine.worker.process.join(10)

        ort.emit_progress = progress
        try:
            pages = engine.predict(sample)
            assert [page.page_index for page in pages] == [0, 1, 2]
            assert completed == [(1, device.name), (2, "CPU"), (3, "CPU")], completed
            print(completed)
        finally:
            ort.emit_progress = real_progress
            engine.close()
        with ort.ONNXEngine(lab/"converted-paddle311", ort.DEFAULT_MANIFEST) as cpu:
            baseline = cpu.predict(sample)
        for a, b in zip(pages, baseline, strict=True):
            assert [(t.text,t.polygon) for t in a.blocks] == [(t.text,t.polygon) for t in b.blocks]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    main(parser.parse_args().lab.resolve())
