"""Real CPU inference using a generated invoice; never reads business documents."""
from pathlib import Path
import json
import os
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image,ImageDraw,ImageFont
from standalone.workflow import StandaloneOptions,run_standalone
from order_date.ocr_runtime import device_context
from order_date.model_manager import inspect_models

models=Path(os.environ["INVOICE_SMOKE_MODELS"])
assert inspect_models(models).ready
root=Path(tempfile.mkdtemp(prefix="invoice-platform-ocr-"))
source=root/"input";source.mkdir()
image=Image.new("RGB",(1000,700),"white")
font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",36)
ImageDraw.Draw(image).multiline_text((60,50),"电子发票（合成测试）\n发票号码：12345678\n开票日期：2026-11-18\n项目名称：打印纸\n价税合计：113.00元",fill="black",font=font,spacing=30)
image.save(source/"synthetic-invoice.png")
os.environ["LOCALAPPDATA"]=str(root/"settings")
os.environ["INVOICE_MODELS_DIR"]=str(models)
started=time.perf_counter()
with device_context("cpu"):
    workspace=run_standalone(StandaloneOptions(source,root/"output",models_dir=models,auto_associate=False))
assert len(workspace.documents)==1
document=workspace.documents[0]
assert document.evidence or document.detected
result={"seconds":round(time.perf_counter()-started,2),"documents":len(workspace.documents),"kind":document.kind,
        "amount":document.values.get("invoice_amount"),"issues":document.warnings,"root":str(root),"synthetic":True}
output=Path(__file__).resolve().parents[1]/"validation-local";output.mkdir(exist_ok=True)
(output/"ocr-smoke.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(result,ensure_ascii=False))
