"""Synthetic, read-only baseline. Never opens a real workspace or saves preferences."""
import json
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import invoice_attachment_gui as gui

gui.read_preferences = lambda: {}
gui.inspect_models = lambda: SimpleNamespace(ready=True, message="synthetic baseline")
app = gui.InvoiceAttachmentApp()
measurements = []
try:
    for name, tab in (("table", app.table_page), ("standalone", app.standalone_scroll)):
        app.notebook.select(tab)
        app.geometry("1100x760")
        app.update()
        samples = []
        for i in range(1, 31):
            started = time.perf_counter()
            app.geometry(f"{1100+(i%30)*9}x{760+(i%20)*5}")
            app.update()
            samples.append((time.perf_counter()-started)*1000)
        measurements.append(dict(page=name, count=0, medianMs=statistics.median(samples),
                                 p95Ms=sorted(samples)[int(len(samples)*.95)], maxMs=max(samples)))
finally:
    app.destroy()
output = Path(__file__).resolve().parents[1]/"validation-local"
output.mkdir(exist_ok=True)
(output/"tk-baseline.json").write_text(json.dumps(measurements, indent=2), encoding="utf-8")
print(json.dumps(measurements, indent=2))
