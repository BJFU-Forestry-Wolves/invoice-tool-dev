"""Run inside the CPU container with read-only synthetic input and model mounts."""
from pathlib import Path
import json
import os
import tempfile
import time
import shutil
from standalone.workflow import StandaloneOptions,run_standalone
from order_date.ocr_runtime import device_context
from order_date.model_manager import inspect_models

models=Path('/models')
assert inspect_models(models).ready
root=Path(tempfile.mkdtemp(prefix='invoice-linux-ocr-'))
source=root/'input';source.mkdir()
shutil.copyfile('/synthetic/synthetic-invoice.png',source/'synthetic-invoice.png')
os.environ['LOCALAPPDATA']=str(root/'settings')
os.environ['INVOICE_MODELS_DIR']=str(models)
started=time.perf_counter()
with device_context('cpu'):
    workspace=run_standalone(StandaloneOptions(source,root/'output',models_dir=models,auto_associate=False))
assert len(workspace.documents)==1
document=workspace.documents[0]
assert document.evidence or document.detected
assert document.kind=='invoice'
assert document.values.get('invoice_amount')=='113.00'
print(json.dumps({'synthetic':True,'seconds':round(time.perf_counter()-started,2),
                  'documents':1,'kind':document.kind,'amount':document.values.get('invoice_amount')}))
