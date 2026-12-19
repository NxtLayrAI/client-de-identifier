# PyInstaller recipe. Build from the project root:
#   pyinstaller packaging/deidentify.spec --noconfirm
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hidden = [], [], []
for pkg in ("spacy", "thinc", "en_core_web_md", "presidio_analyzer", "rapidocr_onnxruntime",
            "pypdfium2", "pypdfium2_raw", "onnxruntime", "cv2", "webview", "docx", "srsly", "blis", "cymem",
            "preshed", "murmurhash", "spacy_legacy", "spacy_loggers", "catalogue", "confection",
            "weasel", "tldextract", "phonenumbers"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hidden += h

datas += [("../deid/ui/index.html", "deid/ui"), ("../deid/models", "deid/models")]

# Microsoft Visual C++ runtime, shipped inside the app. The picture reader
# (onnxruntime, OpenCV) needs a recent copy, and locked-down work PCs often
# have an old one or none, which users can't install without admin rights.
# Copied next to the program so it loads first. Microsoft allows this
# ("app-local" deployment of the redistributable files).
VC_DLLS = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
           "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll")
if sys.platform == "win32":
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    missing = []
    for name in VC_DLLS:
        src = sysdir / name
        if src.exists():
            binaries.append((str(src), "."))
        else:
            missing.append(name)
    if {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"} & set(missing):
        raise SystemExit(f"Visual C++ runtime not found on the build machine: {missing}")
    print("bundled VC++ runtime from", sysdir, "missing:", missing or "none")

a = Analysis(
    ["launch.py"],
    pathex=[".."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden + ["deid", "deid.ui.app", "spacy.lang.en", "clr"],
    excludes=["torch", "tensorflow", "transformers", "matplotlib", "tkinter", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ClientDeidentifier",
    console=False,
    icon=None,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ClientDeidentifier")

# Mac preview build (for us to look at the app; the free download is Windows only).
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Client De-identifier.app", bundle_identifier="ai.nxtlayr.deidentifier")
