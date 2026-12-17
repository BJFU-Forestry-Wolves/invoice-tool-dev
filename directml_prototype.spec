# Local experiment only. The Electron packaging entry points are independent.
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

datas = []
for package in ("paddleocr", "paddlex", "onnxruntime"):
    datas += collect_data_files(package)
for distribution in ("paddleocr", "paddlex", "Pillow", "imagesize", "opencv-contrib-python",
                     "pyclipper", "pypdfium2", "python-bidi", "shapely", "onnxruntime-directml"):
    datas += copy_metadata(distribution, recursive=True)

hidden = ["paddleocr._pipelines.ocr", "paddlex.inference.pipelines.ocr",
          "paddlex.inference.pipelines.doc_preprocessor",
          "paddlex.inference.models.image_classification", "paddlex.inference.models.text_detection",
          "paddlex.inference.models.text_recognition", "paddlex.inference.models.runners.onnxruntime_runner",
          "paddlex.inference.models.engines.onnxruntime"]
analysis = Analysis(["scripts/directml_cli.py"], pathex=["."],
                    binaries=collect_dynamic_libs("onnxruntime"), datas=datas,
                    hiddenimports=hidden, runtime_hooks=["p0/paddlex_runtime_hook.py"],
                    excludes=["paddle", "onnx", "paddle2onnx", "polygraphy", "IPython",
                              "matplotlib", "modelscope", "notebook", "pytest", "tkinter"])
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="InvoiceDirectMLPrototype",
          console=True, manifest="app.manifest")
coll = COLLECT(exe, analysis.binaries, analysis.datas, name="InvoiceDirectMLPrototype")
