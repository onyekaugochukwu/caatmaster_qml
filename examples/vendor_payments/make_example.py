"""Builds the example data files and vendor_payments.caatflow.

    python examples/vendor_payments/make_example.py

The workflow is built the way an auditor builds it in the app (import two
files, add tests, join, summarise) and saved with the engine's own
save_workflow, so it is exactly what the app would export.
"""
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "engine" / "src"))

from caatmaster.core import dataset_graph as g                       # noqa: E402
from caatmaster.core.caat_format import save_workflow                 # noqa: E402
from caatmaster.core.data_processor import TransformationPipeline     # noqa: E402
from caatmaster.core.project_manager import Dataset, Project, file_fingerprint  # noqa: E402
from caatmaster.core.safe_import import safe_read                     # noqa: E402
from caatmaster.services.operation_forms import coerce, run           # noqa: E402

DATA = HERE / "data"
VENDORS = [(f"V{1000 + i}", name) for i, name in enumerate(
    ["Acme Supplies", "Bolt Logistics", "Crane Hire", "Delta Foods", "Eko Power", "Fola Print",
     "Gidi Motors", "Harmattan IT", "Ikeja Cleaning", "Jos Tin", "Kano Leather", "Lekki Marine"])]


def bank(i: int, rng) -> str:
    return f"0{rng.randint(10**8, 10**9 - 1)}"


def write_data():
    rng = random.Random(2026)
    DATA.mkdir(parents=True, exist_ok=True)
    master = {v: bank(i, rng) for i, (v, _) in enumerate(VENDORS)}
    with open(DATA / "vendor_master.csv", "w", newline="") as f:
        f.write("Vendor_ID,Vendor_Name,Master_Bank_Account\n")
        for v, name in VENDORS:
            f.write(f"{v},{name},{master[v]}\n")

    def month(path: Path, n: int, seed: int, dupes: int, mismatches: int, big: int, broken: bool = False):
        r = random.Random(seed)
        rows = []
        for i in range(n):
            v, name = VENDORS[r.randrange(len(VENDORS))]
            amount = round(r.uniform(50_000, 4_000_000), 2)
            rows.append([f"PAY-{seed}-{i:05d}", v, f"2026-{seed % 100:02d}-{1 + r.randrange(28):02d}",
                         f"{amount:,.2f}", master[v], r.choice(["Invoice", "Advance", "Retention"])])
        for k in range(dupes):           # same vendor, same amount, paid twice
            src = rows[r.randrange(n)]
            rows.append([f"PAY-{seed}-D{k}", src[1], src[2], src[3], src[4], src[5]])
        for k in range(mismatches):      # paid into an account not on the master file
            rows[r.randrange(n)][4] = bank(99, r)
        for k in range(big):             # over the approval limit
            rows[r.randrange(n)][3] = f"{r.uniform(26_000_000, 90_000_000):,.2f}"
        with open(path, "w", newline="") as f:
            f.write("Payment_ID,Vendor_ID,Paid_On,Amount,Bank_Account,Memo\n")
            for row in rows:
                f.write(",".join(f'"{c}"' if "," in c else c for c in row) + "\n")
            if broken:                   # a row the export truncated mid-quote
                f.write('PAY-BROKEN-1,V1003,2026-12-14,"1,250,000.00\n')

    month(DATA / "payments_2026_11.csv", 400, 11, dupes=0, mismatches=0, big=0)
    month(DATA / "payments_2026_12.csv", 420, 12, dupes=2, mismatches=1, big=1)
    month(DATA / "payments_2026_12_bad_export.csv", 420, 12, dupes=2, mismatches=1, big=1, broken=True)


def add_input(p: Project, name: str, path: Path) -> Dataset:
    r = safe_read(str(path))
    ds = Dataset(name=name, dataframe=r.frame, source_file_path=str(path))
    ds.fingerprint = file_fingerprint(str(path), r.frame)
    ds.import_report = r.report.to_dict()
    ds.set_pipeline(TransformationPipeline(r.frame))
    ds.transformation_pipeline.set_parameters(p.parameters)
    p.add_dataset(ds)
    return ds


def add_derived(p: Project, name: str, parent: Dataset, op: str, params: dict, refs: dict = None) -> Dataset:
    def other(n):
        return next(d for d in p.list_datasets() if d.name == n).get_current_dataframe()
    params = coerce(op, params)
    out, _ = run(op, params, parent.get_current_dataframe(), dataset_frame=other, parameters=p.parameters)
    recipe = dict(params)
    if refs:
        recipe[g.DATASET_REFS] = {n: d.id for n, d in refs.items()}
    ids = [parent.id] + [d.id for d in (refs or {}).values()]
    ds = Dataset(name=name, dataframe=out, source_dataset_ids=ids, source_operation=op, source_params=recipe)
    ds.set_pipeline(TransformationPipeline(out))
    ds.transformation_pipeline.set_parameters(p.parameters)
    p.add_dataset(ds)
    g.mark_built(p, ds)
    return ds


def build_workflow():
    p = Project(name="Vendor payments, monthly", client_name="Example client",
                engagement_type="financial audit", phase="fieldwork")
    p.parameters = {"approval_limit": 25_000_000}
    pay = add_input(p, "Payments", DATA / "payments_2026_11.csv")
    vend = add_input(p, "Vendors", DATA / "vendor_master.csv")
    pay.input_slot, vend.input_slot = "Payments", "Vendors"
    pay.metadata["file_pattern"] = "payments_2026_*.csv"     # this month's export in a drop folder
    vend.metadata["file_pattern"] = "vendor_master*.csv"

    pp = pay.transformation_pipeline
    pp.add_step("audit_duplicate_detection", coerce("audit_duplicate_detection", {"columns": ["Vendor_ID", "Amount"]}))
    pp.add_step("sql_query", {"query": "SELECT *, Amount > {{approval_limit}} AS over_approval_limit_flag FROM df"})

    joined = add_derived(p, "Payments with vendor", pay, "join_datasets",
                         {"right_dataset": "Vendors", "left_key": "Vendor_ID", "right_key": "Vendor_ID",
                          "join_type": "left"}, refs={"Vendors": vend})
    joined.transformation_pipeline.add_step(
        "sql_query", {"query": "SELECT *, (Master_Bank_Account IS NULL OR Bank_Account <> Master_Bank_Account) "
                               "AS bank_account_mismatch_flag FROM df"})
    add_derived(p, "Totals by vendor", joined, "group_summary",
                {"group_columns": ["Vendor_Name"], "value_column": "Amount", "aggregations": ["sum", "count"]})

    pay.contract = {"columns": [{"name": "Payment_ID", "type": "text", "required": True},
                                {"name": "Vendor_ID", "type": "text", "required": True},
                                {"name": "Paid_On", "type": "date", "format": "%Y-%m-%d"},
                                {"name": "Amount", "type": "number", "required": True},
                                {"name": "Bank_Account", "type": "text"}],
                    "reject_tolerance": 0}
    vend.contract = {"columns": [{"name": "Vendor_ID", "type": "text", "required": True},
                                 {"name": "Vendor_Name", "type": "text"},
                                 {"name": "Master_Bank_Account", "type": "text"}]}
    p.metadata["workflow"] = {
        "outputs": {"project": True, "report": "html", "workbook": True, "extracts": True,
                    "datasets": ["Totals by vendor"]},
        # Any duplicate or bank mismatch is a finding; up to 2 payments over
        # the approval limit a month are expected and approved separately.
        "rules": {"max_findings": {"*": 0, "over_approval_limit_flag": 2}},
        "ai": {"allowed": False, "max_calls": 0},
    }
    out = HERE / "vendor_payments.caatflow"
    save_workflow(p, str(out), author="example")
    print(out)


def write_drop_folder():
    """data/clean: a drop folder holding one clean month, for --input-dir."""
    import shutil
    (DATA / "clean").mkdir(exist_ok=True)
    for name in ("payments_2026_11.csv", "vendor_master.csv"):
        shutil.copy(DATA / name, DATA / "clean" / name)


if __name__ == "__main__":
    write_data()
    write_drop_folder()
    build_workflow()
