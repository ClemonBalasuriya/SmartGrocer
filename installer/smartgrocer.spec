# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build for SmartGrocer POS 3.0 (Windows). Run from the SmartGrocer folder:
#     venv\Scripts\pyinstaller --noconfirm --clean installer\smartgrocer.spec
# (installer\build_windows.bat does this, after running the tests.)
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

hidden = (collect_submodules("uvicorn") + collect_submodules("starlette") + collect_submodules("fastapi")
          + collect_submodules("pydantic") + collect_submodules("reportlab.graphics.barcode")
          + ["openpyxl", "jinja2", "itsdangerous", "multipart", "keyring.backends.Windows",
             "win32print", "win32api", "statsmodels.tsa.statespace._filters", "customtkinter", "pyzbar",
             # 3.7: licence checks (imported lazily) and the optional card-terminal port listing
             "smartgrocer_cloud", "smartgrocer_cloud.licensing", "serial.tools.list_ports"])

datas = [
    (os.path.join(ROOT, "smartgrocer", "dashboard", "templates"), os.path.join("smartgrocer", "dashboard", "templates")),
    (os.path.join(ROOT, "smartgrocer", "data"), os.path.join("smartgrocer", "data")),
] + collect_data_files("customtkinter") + collect_data_files("reportlab") + collect_data_files("pyzbar")

a = Analysis([os.path.join(ROOT, "main.py")], pathex=[ROOT], datas=datas, hiddenimports=hidden,
             excludes=["pytest", "tests"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SmartGrocer", console=False,
          icon=os.path.join(SPECPATH, "smartgrocer.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SmartGrocer")
