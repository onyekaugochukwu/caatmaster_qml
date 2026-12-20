"""The headless runner: exit codes, inputs from arguments / environment /
a folder, parameters, rules, AI policy, outputs and run.json, and the CLI
and Python API giving the same result."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import polars as pl
import pytest

from caatmaster import run_workflow
from caatmaster.core.caat_format import load_workflow

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "vendor_payments"


@pytest.fixture
def ex(tmp_path):
    d = tmp_path / "vendor_payments"
    shutil.copytree(EXAMPLE, d, ignore=shutil.ignore_patterns("make_example.py", "__pycache__"))
    return d


def args(ex, month="12"):
    return {"Payments": str(ex / "data" / f"payments_2026_{month}.csv"),
            "Vendors": str(ex / "data" / "vendor_master.csv")}


def run(ex, month="12", **kw):
    kw.setdefault("use_env", False)
    return run_workflow(ex / "vendor_payments.caatflow", inputs=args(ex, month), **kw)


def test_clean_month_exits_0(ex, tmp_path):
    r = run(ex, "11", out_dir=tmp_path / "out")
    assert r.exit_code == 0 and r.status == "clean", r.manifest["run"]["message"]
    m = json.loads((tmp_path / "out" / "run.json").read_text())
    assert m["run"]["exit_code"] == 0 and m["findings"] == []
    assert m["inputs"]["Payments"]["statement"] == "400 records in file · 400 loaded · 0 rejected"
    assert len(m["inputs"]["Payments"]["sha256"]) == 64
    assert all(c["passed"] for c in m["inputs"]["Payments"]["contract_checks"])
    assert m["parameters"] == {"approval_limit": 25_000_000}
    assert [d["name"] for d in m["datasets"]] == ["Payments", "Vendors", "Payments with vendor", "Totals by vendor"]
    assert m["datasets"][0]["steps"][0]["rows_in"] == 400
    for f in ("Vendor_payments_monthly.caat", "report.html", "findings.xlsx", "datasets/Totals_by_vendor.csv"):
        assert (tmp_path / "out" / f).exists(), f


def test_findings_over_limits_exit_1(ex, tmp_path):
    r = run(ex, "12", out_dir=tmp_path / "out")
    assert r.exit_code == 1, r.manifest["run"]["message"]
    f = {x["finding"]: x for x in r.manifest["findings"]}
    assert f["is_duplicate"]["count"] == 4 and f["is_duplicate"]["over_limit"]
    assert f["bank_account_mismatch_flag"]["over_limit"]
    assert not f["over_approval_limit_flag"]["over_limit"]          # 1 allowed up to 2
    # A flag the join carries over is counted once, where it was raised.
    assert [x["dataset"] for x in r.manifest["findings"] if x["finding"] == "is_duplicate"] == ["Payments"]
    dup = pl.read_csv(tmp_path / "out" / "findings" / "Payments__is_duplicate.csv")
    assert dup.height == 4


def test_bad_export_fails_with_the_line(ex, tmp_path):
    r = run(ex, "12_bad_export", out_dir=tmp_path / "out")
    assert r.exit_code == 2
    msg = r.manifest["run"]["message"]
    assert "line 424" in msg and "unclosed quote" in msg
    assert r.manifest["inputs"]["Payments"]["rows_rejected"] == 1
    assert json.loads((tmp_path / "out" / "run.json").read_text())["run"]["status"] == "failed"
    assert not (tmp_path / "out" / "report.html").exists()


def test_parameters_change_the_result(ex, tmp_path):
    r = run(ex, "11", out_dir=tmp_path / "a", params={"approval_limit": "3000000"})
    assert r.exit_code == 1 and r.manifest["parameters"]["approval_limit"] == 3_000_000
    assert any(f["finding"] == "over_approval_limit_flag" and f["over_limit"] for f in r.manifest["findings"])


def test_contract_breach_fails(ex, tmp_path):
    bad = ex / "data" / "vendors_no_names.csv"
    bad.write_text("Vendor_ID,Master_Bank_Account\nV1000,0123456789\n")
    r = run_workflow(ex / "vendor_payments.caatflow", inputs={**args(ex, "11"), "Vendors": str(bad)},
                     out_dir=tmp_path / "o", use_env=False)
    assert r.exit_code == 2 and "data contract" in r.manifest["run"]["message"]
    assert "Vendor_Name" in r.manifest["run"]["message"]


def test_missing_and_unknown_inputs(ex, tmp_path):
    r = run_workflow(ex / "vendor_payments.caatflow", inputs={"Payments": args(ex)["Payments"]},
                     out_dir=tmp_path / "o", use_env=False)
    assert r.exit_code == 2 and "No file given for input Vendors" in r.manifest["run"]["message"]
    r = run_workflow(ex / "vendor_payments.caatflow", inputs={**args(ex), "GL": "x.csv"},
                     out_dir=tmp_path / "o2", use_env=False)
    assert r.exit_code == 2 and "No input slot named GL" in r.manifest["run"]["message"]


def test_inputs_from_environment_and_folder(ex, tmp_path, monkeypatch):
    monkeypatch.setenv("CAATMASTER_INPUT_PAYMENTS", args(ex, "11")["Payments"])
    monkeypatch.setenv("CAATMASTER_INPUT_Vendors", args(ex)["Vendors"])
    monkeypatch.setenv("CAATMASTER_PARAM_APPROVAL_LIMIT", "26000000")    # as Windows would have it
    r = run_workflow(ex / "vendor_payments.caatflow", out_dir=tmp_path / "env")
    assert r.exit_code == 0, r.manifest["run"]["message"]
    assert r.manifest["parameters"]["approval_limit"] == 26_000_000

    # A drop folder: files are found by the names the workflow was built on.
    drop = tmp_path / "drop"
    drop.mkdir()
    shutil.copy(args(ex, "11")["Payments"], drop / "payments_2026_11.csv")
    shutil.copy(args(ex)["Vendors"], drop / "vendor_master.csv")
    r = run_workflow(ex / "vendor_payments.caatflow", input_dir=drop, out_dir=tmp_path / "dir", use_env=False)
    assert r.exit_code == 0, r.manifest["run"]["message"]


def test_rerun_into_same_folder_clears_old_outputs(ex, tmp_path):
    out = tmp_path / "out"
    run(ex, "12", out_dir=out)
    assert (out / "findings" / "Payments__is_duplicate.csv").exists()
    run(ex, "11", out_dir=out)
    assert not (out / "findings" / "Payments__is_duplicate.csv").exists()
    assert json.loads((out / "run.json").read_text())["run"]["exit_code"] == 0


def test_ai_steps_need_permission(ex, tmp_path):
    doc = load_workflow(str(ex / "vendor_payments.caatflow"))
    node = next(n for n in doc["graph"]["datasets"] if n["name"] == "Payments")
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    ai_op = next(k for k, v in OPERATION_REGISTRY.items() if v.get("category") == "ai")
    node["pipeline"]["steps"].append({"operation_id": ai_op, "params": {}, "step_number": 3, "enabled": True})
    r = run_workflow(doc, inputs=args(ex, "11"), out_dir=tmp_path / "o", use_env=False)
    assert r.exit_code == 2 and "AI isn't allowed" in r.manifest["run"]["message"]
    assert r.manifest["ai"]["steps"]


def test_snapshots_are_left_out_with_a_warning(ex, tmp_path):
    doc = load_workflow(str(ex / "vendor_payments.caatflow"))
    tot = next(n for n in doc["graph"]["datasets"] if n["name"] == "Totals by vendor")
    tot["kind"] = "snapshot"
    doc["outputs"]["datasets"] = []
    r = run_workflow(doc, inputs=args(ex, "11"), out_dir=tmp_path / "o", use_env=False)
    assert r.exit_code == 0
    assert any("snapshot" in w for w in r.manifest["warnings"])
    assert "Totals by vendor" not in [d["name"] for d in r.manifest["datasets"]]


def test_cli_and_python_give_the_same_result(ex, tmp_path):
    cmd = [sys.executable, "-m", "caatmaster", "run", str(ex / "vendor_payments.caatflow"),
           "-i", f"Payments={args(ex)['Payments']}", "-i", f"Vendors={args(ex)['Vendors']}",
           "-o", str(tmp_path / "cli"), "--json"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAATMASTER_")}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
    assert p.returncode == 1, p.stderr
    cli = json.loads(p.stdout)
    py = run(ex, "12", out_dir=tmp_path / "py").manifest
    strip = lambda m: {k: m[k] for k in ("inputs", "datasets", "findings", "parameters", "outputs")}
    assert json.dumps(strip(cli), default=str) == json.dumps(strip(py), default=str)
    a = pl.read_csv(tmp_path / "cli" / "datasets" / "Totals_by_vendor.csv")
    b = pl.read_csv(tmp_path / "py" / "datasets" / "Totals_by_vendor.csv")
    assert a.equals(b)


def test_cli_inspect_and_version(ex, tmp_path):
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    ok = subprocess.run([sys.executable, "-m", "caatmaster", "inspect", args(ex)["Payments"]],
                        capture_output=True, text=True, env=env, timeout=120)
    assert ok.returncode == 0 and "422 records in file" in ok.stdout
    bad = subprocess.run([sys.executable, "-m", "caatmaster", "inspect", "--json",
                          str(ex / "data" / "payments_2026_12_bad_export.csv")],
                         capture_output=True, text=True, env=env, timeout=120)
    assert bad.returncode == 2 and json.loads(bad.stdout)["rejects"][0]["line"] == 424
    v = subprocess.run([sys.executable, "-m", "caatmaster", "version"], capture_output=True, text=True, env=env)
    assert v.stdout.startswith("caatmaster ")


def test_invalid_workflow_file(tmp_path):
    f = tmp_path / "x.caatflow"
    f.write_text("{not json")
    r = run_workflow(f, out_dir=tmp_path / "o", use_env=False)
    assert r.exit_code == 2 and "not a valid workflow" in r.manifest["run"]["message"]


def test_findings_register_carries_across_runs(ex, tmp_path, monkeypatch):
    import json
    monkeypatch.delenv("CAATMASTER_FINDINGS_REGISTER", raising=False)
    out = tmp_path / "out"
    r1 = run(ex, "12", out_dir=out)
    reg_file = out / "findings-register.json"
    assert reg_file.exists() and r1.manifest["findings_register"]["new"] >= 1
    entries = json.loads(reg_file.read_text())["entries"]
    key = next(iter(entries))
    entries[key]["owner"] = "AP manager"                      # the auditor's follow-up
    reg_file.write_text(json.dumps({"entries": entries}))
    r2 = run(ex, "12", out_dir=out)                          # same folder: register kept, not cleared
    assert r2.manifest["findings_register"]["new"] == 0
    assert json.loads(reg_file.read_text())["entries"][key]["owner"] == "AP manager"
    assert len(json.loads(reg_file.read_text())["entries"][key]["history"]) == 2
