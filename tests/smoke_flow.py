"""Headless end-to-end flow: new project, import CSV and Excel, steps, join,
SQL dataset, save, reopen, undo/delete/move steps."""
import os, sys, tempfile
TMP = tempfile.gettempdir().replace("\\", "/")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine/src")]
from caatmaster.core import app_settings; app_settings.use_json_backend()
from PySide6.QtGui import QGuiApplication
app = QGuiApplication([])
from app.backend import Backend

# Input files: a payments CSV and a workbook with a Payments sheet.
import polars as pl, xlsxwriter
pay = pl.DataFrame({
    "Payment_ID": [f"P{5000 + i}" for i in range(40)],
    "Vendor_ID": [f"V{1000 + (i * 7) % 31}" for i in range(40)],
    "Paid_On": [f"2026-{1 + i % 12:02d}-{1 + (i * 3) % 28:02d}" for i in range(40)],
    "Amount": [round(250000 + (i * 7919) % 6000000 + i / 100, 2) for i in range(40)],
    "Bank_Account": [f"0{(i * 104729) % 10**9:09d}" for i in range(40)],
})
pay.write_csv(f"{TMP}/vendors_pay.csv")
with xlsxwriter.Workbook(f"{TMP}/book.xlsx") as wb:
    pay.write_excel(wb, worksheet="Payments")
    pl.DataFrame({"Note": ["prepared by smoke test"]}).write_excel(wb, worksheet="Notes")

b = Backend(lambda: {}); msgs = []
b.toast.connect(lambda m, k: msgs.append((k, m)) or print(f"  [{k}] {m}"))
b.newProject("Flow test", "Client", "financial audit", "planning")
b.importFile(f"{TMP}/vendors_pay.csv", "", "")
print("sheets", b.excelSheets(f"{TMP}/book.xlsx"))
b.importFile(f"{TMP}/book.xlsx", "Payments", "Pay_xlsx")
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
# Recompute: a step on the GL makes the datasets made from it out of date;
# updating rebuilds them from the GL's new output.
assert b.staleCount >= 2, b.staleCount
b.updateStale()
assert b.staleCount == 0
joined = next(d for d in b.project.list_datasets() if d.name == "Joined")
assert joined.get_current_dataframe().height == b._frame.height, "join not rebuilt from the filtered GL"
lin = b.lineage
assert len(lin["nodes"]) == b.datasetCount and len(lin["edges"]) >= 3
print("recompute ok", [(n["name"], n["kind"]) for n in lin["nodes"]])
b.exportData("dataset", f"{TMP}/out.xlsx"); b.exportData("sql", f"{TMP}/out.csv")
b.saveProjectAs(f"{TMP}/flow.caat"); b.closeProject(); b.openProject(f"{TMP}/flow.caat")
print("reopened", b.projectName, b.datasetCount, b.datasetName, b.stepCount, b.rowCount)
b.deleteStep(1); print("after delete", b.stepCount, b.rowCount)
# Safe import: a broken file is refused until its bad rows are set aside,
# then they're a finding with line numbers.
broken = os.path.join(ROOT, "tests", "data", "broken_payments.csv")
info = b.inspectImport(broken, "", "", "", "auto")
assert info["statement"] == "5 records in file · 3 loaded · 2 rejected", info["statement"]
assert [r["line"] for r in info["rejects"]] == [3, 5], info["rejects"]
assert not b.importInspected("Broken", False)   # refused: expected error toast below
assert b.importInspected("Broken", True)
assert b.completeness.endswith("2 rejected") and b.findings[0]["column"] == "__import_rejects__"
print("safe import", b.completeness)

errors = [m for k, m in msgs if k == "error" and not m.startswith("Not imported: 2 rows")]
print("ERRORS:", errors)
assert b.datasetCount >= 4 and b.stepCount >= 0, "reopen lost datasets"
sys.exit(1 if errors else 0)
