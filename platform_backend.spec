from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

datas=[]
for package in ("paddleocr","paddlex","fastapi","onnxruntime"):
    datas+=collect_data_files(package)
for distribution in ("paddleocr","onnxruntime-directml","paddlex","Pillow","imagesize","opencv-contrib-python","pyclipper","pypdfium2",
                     "python-bidi","shapely","psutil","fastapi","uvicorn","sqlalchemy","argon2-cffi","python-multipart"):
    datas+=copy_metadata(distribution,recursive=True)
datas += [("models/onnx-receipt.txt","models"),("models/manifest.json","models"),("config/release.json","config"),("order_date/rules","order_date/rules"),
          ("payment_info/resources","payment_info/resources"),("dist/web","dist/web")]
hiddenimports=["platform_app.api","platform_app.cli","platform_app.tasks","platform_app.storage",
    "sqlalchemy.dialects.sqlite","uvicorn.logging","uvicorn.loops.auto","uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto","uvicorn.lifespan.on","paddleocr._pipelines.ocr","paddlex.inference.pipelines.ocr",
    "paddlex.inference.pipelines.doc_preprocessor","paddlex.inference.models.image_classification",
    "paddlex.inference.models.text_detection","paddlex.inference.models.text_recognition",
    "paddlex.inference.models.runners.onnxruntime_runner","paddlex.inference.models.engines.onnxruntime"]
a=Analysis(["platform_backend.py"],pathex=[],binaries=collect_dynamic_libs("onnxruntime"),datas=datas,hiddenimports=hiddenimports,
    runtime_hooks=["p0/paddlex_runtime_hook.py"],excludes=["order_date.legacy_runtime","order_date.gpu_worker","platform_app.gpu_component","paddle","onnx","paddle2onnx","polygraphy","IPython","matplotlib","modelscope","notebook","paddle.jit.sot","paddle.tensorrt","pytest","tkinter"],optimize=0)
# NumPy loads its private DLL directory. Only omit an exact duplicate in the root.
from pathlib import Path
import hashlib
def binary_digest(file):
    return hashlib.sha256(Path(file).read_bytes()).digest()
private = {Path(name).name: binary_digest(file) for name,file,_ in a.binaries
           if Path(name).parent.name == "numpy.libs" and Path(name).name.startswith("libscipy_openblas") and name.endswith(".dll")}
a.binaries = [(name,file,kind) for name,file,kind in a.binaries
              if name not in private or binary_digest(file) != private[name]]
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="platform_backend",console=True,manifest="app.manifest")
coll=COLLECT(exe,a.binaries,a.datas,name="platform_backend")
