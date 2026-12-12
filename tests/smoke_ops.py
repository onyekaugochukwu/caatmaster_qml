"""Headless smoke test: open the sample project, preview every generic
operation with plausible parameters, save/reopen a .caat."""
import os, sys, tempfile
TMP = tempfile.gettempdir().replace("\\", "/")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine/src")]
from caatmaster.core import app_settings; app_settings.use_json_backend()
from PySide6.QtGui import QGuiApplication
app = QGuiApplication([])
from app.backend import Backend

b = Backend(lambda: {})
msgs = []; b.toast.connect(lambda m, k: msgs.append((k, m)))
b.openSampleProject()
print(b.projectName, b.datasetName, b.rowCount, len(b.operations), b.inspectColumn, b.inspectStats[:2])
ok = 0; fails = []
for o in b.operations:
    if o["kind"] not in ("step",):
        continue
    info = b.operationInfo(o["id"])
    vals = {}
    for f in info["fields"]:
        k, key = f["kind"], f["key"]
        if k == "column":
            if o["category"] == "datetime" or "date" in key:
                vals[key] = "Posting_Date"
            elif o["category"] in ("math", "statistics", "ml") or any(w in key for w in ("value", "amount", "target", "score", "debit", "credit")):
                vals[key] = "Amount"
            else:
                vals[key] = "Description"
        elif k == "columns":
            vals[key] = ["Amount"] if o["category"] in ("ml", "statistics") and "group" not in key else ["Account"]
        elif f["default"] not in (None, ""):
            vals[key] = f["default"]
        elif k == "select":
            vals[key] = f["options"][0]
    b.previewOperation(o["id"], vals)
    (fails.append((o["id"], b.opPreviewError[:110])) if b.opPreviewError else None)
    ok += not b.opPreviewError
print("preview ok", ok, "failed", len(fails))
for f in fails: print("  ", f)
b.saveProjectAs(f"{TMP}/t1.caat"); b.closeProject(); b.openProject(f"{TMP}/t1.caat")
print(b.projectName, b.datasetCount, msgs[-1])
# Some operations need specific inputs that this generic pass doesn't give
# them; the count guards against operations that used to work breaking.
assert ok >= 87, f"only {ok} operations previewed"
assert msgs[-1][0] == "success" and b.datasetCount == 2, "save/reopen failed"
