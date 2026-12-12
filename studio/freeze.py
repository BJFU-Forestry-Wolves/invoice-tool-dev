import importlib.metadata as meta
import os
import shutil
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
tmp = root / "build/studio/tmp"
tmp.mkdir(exist_ok=True, parents=True)
os.environ.update(TEMP=str(tmp), TMP=str(tmp), PYINSTALLER_CONFIG_DIR=str(tmp / "pycache"))
cmd = [
    sys.executable,
    "-m",
    "PyInstaller",
    "--clean",
    "--noconfirm",
    "--onedir",
    "--console",
    "--noupx",
    "--name",
    "InvoiceEngine",
    "--specpath",
    str(tmp),
    "--workpath",
    str(root / "build/studio/freeze"),
    "--distpath",
    str(root / "build/studio/frozen"),
    "--paths",
    str(root),
    "--collect-data",
    "rapidocr_onnxruntime",
    "--collect-binaries",
    "onnxruntime",
    "--collect-all",
    "pypdfium2_raw",
    "--add-data",
    str(root / "payment_info/resources") + ";payment_info/resources",
    "--add-data",
    str(root / "order_date/rules") + ";order_date/rules",
    "--exclude-module",
    "matplotlib",
    "--exclude-module",
    "pandas",
    "--exclude-module",
    "tkinter",
    "--exclude-module",
    "sympy",
    "--exclude-module",
    "IPython",
    "--exclude-module",
    "pytest",
    "--exclude-module",
    "torch",
    str(root / "studio/worker.py"),
]
subprocess.run(cmd, check=True)
engine = root / "build/studio/frozen/InvoiceEngine"
models = list(engine.rglob("*.onnx"))
if len(models) != 3:
    raise SystemExit(f"Expected three offline models, got {models}")
licenses = engine / "licenses"
licenses.mkdir(exist_ok=True)
for pkg in meta.distributions():
    name = pkg.metadata["Name"]
    if name.lower() in {"pip", "pyinstaller", "setuptools", "pyinstaller-hooks-contrib"}:
        continue
    for f in pkg.files or ():
        if "license" in f.name.lower() or f.name.lower().startswith(("copying", "notice")):
            p = Path(pkg.locate_file(f))
            if p.is_file() and p.suffix not in (".pyc", ".py", ".exe"):
                dest = licenses / name / str(f).replace("../", "").replace("..\\", "")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dest)
shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python-LICENSE.txt")
print("Verified", list(m.name for m in models))
