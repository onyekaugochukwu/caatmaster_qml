"""Headless test of the IFRS/IAS/SOX/COSO wizard operations on fitting data."""
import os, sys, random
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen"); os.environ.setdefault("MPLBACKEND", "Agg")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor/caatmaster_pyside/src"), os.path.join(ROOT, "vendor/caatmaster_pyside")]
from core import app_settings; app_settings.use_json_backend()
from PySide6.QtGui import QGuiApplication; app = QGuiApplication([])
import polars as pl
from app.backend import Backend
from core.project_manager import Dataset

b = Backend(lambda: {}); b.newProject("w", "", "", "")
random.seed(1); n = 50
frames = {
    "loans": pl.DataFrame({"Loan": [f"L{i}" for i in range(n)], "DPD": [random.choice([0, 10, 35, 95]) for _ in range(n)],
                           "Exposure": [random.uniform(1e5, 1e7) for _ in range(n)], "PD": [random.random() * 0.2 for _ in range(n)], "LGD": [0.45] * n}),
    "leases": pl.DataFrame({"Lease": [f"X{i}" for i in range(n)], "Payment": [random.uniform(1e4, 1e5) for _ in range(n)],
                            "Periods": [random.randint(6, 60) for _ in range(n)], "Management_IBR": [random.uniform(0.03, 0.12) for _ in range(n)]}),
    "stock": pl.DataFrame({"SKU": [f"S{i}" for i in range(n)], "Cost": [random.uniform(10, 100) for _ in range(n)], "Selling_Price": [random.uniform(5, 120) for _ in range(n)]}),
    "fx": pl.DataFrame({"Booked_Rate": [random.uniform(1400, 1600) for _ in range(n)], "Benchmark_Rate": [1500.0] * n}),
    "provisions": pl.DataFrame({"Prior_Year": [random.uniform(1e5, 1e6) for _ in range(n)], "Current_Year": [random.uniform(1e5, 1e6) for _ in range(n)]}),
    "dta": pl.DataFrame({"DTA_Balance": [random.uniform(1e5, 1e6) for _ in range(n)], "Tax_Rate": [0.3] * n, "Utilization_Years": [random.randint(1, 8) for _ in range(n)]}),
    "risks": pl.DataFrame({"Category": [random.choice(["IT Security", "Sales", "Treasury"]) for _ in range(n)], "Risk_Score": [random.randint(1, 25) for _ in range(n)]}),
    "access": pl.DataFrame({"User": [random.choice(["a", "b", "c"]) for _ in range(n)],
                            "Role": [random.choice(["Create Vendor", "Pay Vendor", "Create PO", "Approve PO"]) for _ in range(n)],
                            "Status": [random.choice(["Active", "Terminated"]) for _ in range(n)]}),
}
for nm, df in frames.items():
    d = Dataset(name=nm, dataframe=df); d.set_pipeline(b._Pipeline(df)); b.project.add_dataset(d)
b._refresh()
fails = 0

def run(ds, op, extra=None):
    global fails
    b.selectDataset(next(d["id"] for d in b.datasetNames if d["name"] == ds))
    info = b.operationInfo(op); vals = {f["key"]: f["default"] for f in info["fields"] if f["default"] is not None}
    vals.update(extra or {})
    b.previewOperation(op, vals)
    fails += bool(b.opPreviewError)
    print(f"{op:28s}", b.opPreviewError[:110] or b.opPreviewInfo.get("newColumns"))

run("loans", "ifrs9_staging")
run("loans", "ifrs9_scenario_ecl", {"mapping": {"exposure": "Exposure", "lgd": "LGD", "pd_base": "PD"}})
run("leases", "ifrs16_lease_liability")
run("stock", "ias2_nrv_writedown")
run("fx", "ias21_fx_rate_check")
run("provisions", "ias37_provision_trend")
run("dta", "ias12_dta_recoverability")
run("risks", "coso_risk_heatmap", {"category_column": "Category", "risk_score_column": "Risk_Score",
                                   "mapping": [{"from": "IT Security", "to": "Control Activities"}, {"from": "Sales", "to": "Risk Assessment"}]})
run("access", "sox_sod_analysis", {"user_column": "User", "action_column": "Role",
                                   "conflicts": [{"a": "Create Vendor", "b": "Pay Vendor", "c": "", "severity": "High"}]})
run("access", "sox_access_review", {"status_column": "Status"})
print("FAILED:", fails)
