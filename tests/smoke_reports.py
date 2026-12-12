"""Headless: run tests, chart, pin, export HTML/PDF/XLSX report."""
import os, sys, tempfile
TMP = tempfile.gettempdir().replace("\\", "/")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen"); os.environ.setdefault("MPLBACKEND", "Agg")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine/src")]
from caatmaster.core import app_settings; app_settings.use_json_backend()
from PySide6.QtGui import QGuiApplication; app = QGuiApplication([])
from app.backend import Backend
from app.theme import ThemeBridge
t = ThemeBridge("fluent_light")
b = Backend(t.colors); errs = []
b.toast.connect(lambda m, k: errs.append(m) if k == "error" else print(" ", m))
b.openSampleProject()
for op, p in [("audit_benford_law", {"column": "Amount"}), ("audit_outlier_detection", {"column": "Amount"}),
              ("audit_duplicate_detection", {"columns": ["Account", "Amount"]})]:
    b.applyOperation(op, p, False, "")
b.renderChart("bar", {"category_column": "Account", "value_column": "Amount"}, 900, 500, "Totals by account")
print("chart", b.chartUrl[-20:], b.chartError)
b.pinChart()
for ext in ("html", "pdf"):
    b.exportReport("FY2026 GL Audit report", "Test", ["overview", "datasets", "trail", "tests", "findings", "charts"], f"{TMP}/report.{ext}")
b.exportAuditWorkbook(f"{TMP}/report.xlsx")
for ext in ("html", "pdf", "xlsx"):
    print(ext, os.path.getsize(f"{TMP}/report.{ext}"))
print("ERRORS:", errs)
sys.exit(1 if errs else 0)
