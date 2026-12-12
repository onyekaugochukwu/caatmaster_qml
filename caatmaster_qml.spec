# PyInstaller spec: CaatMaster (QML) as a Windows folder build.
#   pyinstaller caatmaster_qml.spec --noconfirm
# Output: dist/CaatMaster/CaatMaster.exe (plus its folder), packaged into an
# installer by installer/CaatMaster.iss.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

root = Path(SPECPATH)
engine_src = root / "engine" / "src"

hiddenimports = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickControls2", "PySide6.QtSvg",
    "sqlalchemy.dialects.sqlite", "sqlalchemy.orm", "polars", "duckdb", "pyarrow", "pandas", "numpy",
    "openpyxl", "xlsxwriter", "xlrd", "docx", "pypdf", "fastexcel", "jwt", "keyring", "keyring.backends",
    "keyring.backends.Windows", "matplotlib.backends.backend_agg", "cycler",
]
# The engine imports most modules lazily inside functions: include all of it.
import sys
sys.path.insert(0, str(engine_src))
hiddenimports += collect_submodules("caatmaster")
hiddenimports += collect_submodules("passlib") + collect_submodules("arelle")
for pkg in ("openai", "anthropic", "google.generativeai", "huggingface_hub", "sklearn", "statsmodels", "xgboost", "lightgbm"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

datas = [(str(root / "qml"), "qml"), (str(root / "assets"), "assets")]
datas += collect_data_files("arelle")
binaries = []
for pkg in ("cryptography", "xgboost", "lightgbm"):
    # Skip the packages' own test helpers: xgboost.testing imports pytest and
    # aborts the build when pytest is installed without hypothesis.
    d, b, h = collect_all(pkg, filter_submodules=lambda name: ".testing" not in name and ".tests" not in name)
    datas += d; binaries += b; hiddenimports += h

a = Analysis(
    ["run_caatmaster.py"],
    pathex=[str(root), str(engine_src)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWidgets.QtWebEngine", "matplotlib.backends.backend_tkagg",
              "matplotlib.backends.backend_wxagg", "IPython", "pytest", "gui", "xgboost.testing"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CaatMaster", console=False,
          icon=str(root / "assets" / "caatmaster.ico"), upx=False)
# The same program as a console command: `caatmaster run ...` for scripts,
# Task Scheduler and orchestrators. Built as caatmaster-cli.exe, then copied
# to caatmaster.com: typing `caatmaster` finds the .com before CaatMaster.exe
# (Windows names aren't case-sensitive), the way devenv.com sits by devenv.exe.
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="caatmaster-cli", console=True,
          icon=str(root / "assets" / "caatmaster.ico"), upx=False)
coll = COLLECT(exe, cli, a.binaries, a.datas, name="CaatMaster", upx=False)

import shutil as _shutil
_dist = Path(DISTPATH) / "CaatMaster"
if (_dist / "caatmaster-cli.exe").exists():
    _shutil.copy2(_dist / "caatmaster-cli.exe", _dist / "caatmaster.com")
    (_dist / "caatmaster-cli.exe").unlink()
