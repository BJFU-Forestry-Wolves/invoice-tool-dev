"""Local synthetic PDF probe. Only write summaries and the first detection map."""
import argparse
import os
from pathlib import Path
import numpy as np


def capture(mode, pdf, source, converted, out):
    os.environ.update(INVOICE_MODELS_DIR=str(source), PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="1",
                      DISABLE_MODEL_SOURCE_CHECK="True")
    from order_date.model_manager import DEFAULT_MANIFEST
    from order_date.ocr_engine import PaddleOCREngine
    from paddlex.inference.models.text_detection.processors import DBPostProcess
    if mode == "cuda":
        from order_date.gpu_worker import gpu_check
        gpu_check()
        engine = PaddleOCREngine(source, DEFAULT_MANIFEST, 4, device="gpu:0")
    elif mode == "cpu":
        engine = PaddleOCREngine(source, DEFAULT_MANIFEST, 4)
    else:
        from scripts.directml_devices import enumerate_devices
        from scripts.directml_engine import ONNXEngine
        gpu = next(d for d in enumerate_devices() if d.index == 0)
        engine = ONNXEngine(converted, DEFAULT_MANIFEST, gpu)
    original = DBPostProcess.process
    seen = False

    def probe(self, pred, shape, thresh, box_thresh, unclip_ratio):
        nonlocal seen
        result = original(self, pred, shape, thresh, box_thresh, unclip_ratio)
        if not seen:
            seen = True
            np.savez(out / (mode + ".npz"), prob=pred, shape=shape, thresh=thresh, boxes=result[0])
            if mode == "dml":
                for base in ("cpu", "cuda"):
                    with np.load(out / (base + ".npz")) as reference:
                        assert np.array_equal(reference["shape"], shape) and reference["thresh"] == thresh
                        diff = reference["prob"] - pred
                        changed = (reference["prob"] > thresh) != (pred > thresh)
                        patched = np.where(changed, reference["prob"], pred)
                        replay = original(self, patched, shape, thresh, box_thresh, unclip_ratio)
                        print(base, "max", float(np.max(np.abs(diff))), "threshold", thresh,
                              "flips", int(changed.sum()), "raw boxes equal", np.array_equal(reference["boxes"], result[0]),
                              "replay equal", np.array_equal(reference["boxes"], replay[0]))
        return result

    DBPostProcess.process = probe
    try:
        pages = engine.predict(pdf)
        print(mode, pages[0].blocks[3].polygon)
        assert seen
    finally:
        DBPostProcess.process = original


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["cuda", "cpu", "dml"])
    parser.add_argument("source", type=Path)
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    capture(args.mode, (args.lab/"cases/10-multi-page.pdf").resolve(), args.source.resolve(),
            args.lab/"converted-paddle311", args.lab)
