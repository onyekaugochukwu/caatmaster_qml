"""Headless end-to-end flow: new project, import CSV and Excel, steps, join,
SQL dataset, save, reopen, undo/delete/move steps."""
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor/caatmaster_pyside/src"), os.path.join(ROOT, "vendor/caatmaster_pyside")]
from core import app_settings; app_settings.use_json_backend()
from PySide6.QtGui import QGuiApplication
app = QGuiApplication([])
from app.backend import Backend

b = Backend(lambda: {}); msgs = []
b.toast.connect(lambda m, k: msgs.append((k, m)) or print(f"  [{k}] {m}"))
b.newProject("Flow test", "Client", "financial audit", "planning")
b.importFile("/tmp/vendors_pay.csv", "", "")
print("sheets", b.excelSheets("/tmp/book.xlsx"))
b.importFile("/tmp/book.xlsx", "Payments", "Pay_xlsx")
b.selectDataset(b.datasetNames[0]["id"])
assert b.applyOperation("filter_rows", {"column": "Amount", "operator": ">", "value": "1000000"}, False, "")
assert b.applyOperation("text_uppercase", {"column": "Vendor_ID"}, False, "")
print("steps", b.stepCount, b.rowCount, b.columnNames)
b.setStepEnabled(1, False); print("disabled step1 rows", b.rowCount)
b.setStepEnabled(1, True); b.moveStep(2, -1); print("moved", [s["title"] for s in b.steps._items] if hasattr(b.steps, "_items") else "")
b.openSampleProject()  # replaces project
b.selectDataset(b.datasetNames[0]["id"])
assert b.applyOperation("join_datasets", {"right_dataset": "Vendor_Master", "left_key": "Account", "right_key": "Vendor_ID", "join_type": "left"}, False, "Joined")
b.runSql("SELECT Account, SUM(Amount) s FROM gl_journal_fy2026 GROUP BY 1"); print("sql", b.sqlInfo, b.sqlError)
b.sqlResultToDataset("", "By_account")
b.selectDataset(next(d["id"] for d in b.datasetNames if d["name"] == "GL_Journal_FY2026"))
b.sqlAsStep("SELECT * FROM gl_journal_fy2026 WHERE Amount > {{materiality}} / 10")
print("datasets", [d["name"] for d in b.datasetNames], "steps", b.stepCount)
b.exportData("dataset", "/tmp/out.xlsx"); b.exportData("sql", "/tmp/out.csv")
b.saveProjectAs("/tmp/flow.caat"); b.closeProject(); b.openProject("/tmp/flow.caat")
print("reopened", b.projectName, b.datasetCount, b.datasetName, b.stepCount, b.rowCount)
b.deleteStep(1); print("after delete", b.stepCount, b.rowCount)
errors = [m for k, m in msgs if k == "error"]
print("ERRORS:", errors)
