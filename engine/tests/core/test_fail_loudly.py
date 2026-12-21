"""Fail loudly: a step never silently does nothing, never silently ignores
a setting, and treats a blank as missing. Each test reproduces a fault
found in the specialised-workflow review of December 2026."""
import inspect
import re

import polars as pl
import pytest

from caatmaster.core import dataset_graph as g
from caatmaster.core.data_processor import (DataProcessor, StepInputError, TransformationPipeline,
                                            validate_step_inputs)
from caatmaster.core.operation_registry import OPERATION_REGISTRY
from caatmaster.core.project_manager import Dataset, Project, file_fingerprint
from caatmaster.core.safe_import import safe_read
from caatmaster.services.engagement_report import project_findings
from caatmaster.services.operation_forms import coerce, run


def op(op_id, params, df, **kw):
    return run(op_id, coerce(op_id, params), df, **kw)[0]


# ----------------------------------------------------------- deficiency 1

def test_renamed_column_fails_the_refresh_instead_of_losing_the_finding(tmp_path):
    f = tmp_path / "leases.csv"
    f.write_text("Lease,Payment,Periods,IBR,Benchmark\nL1,12000,60,0.012,0.011\nL4,7200,48,0.02,0.011\n")
    r = safe_read(str(f))
    p = Project(name="p")
    ds = Dataset(name="Leases", dataframe=r.frame, source_file_path=str(f))
    ds.fingerprint = file_fingerprint(str(f), r.frame)
    ds.set_pipeline(TransformationPipeline(r.frame))
    p.add_dataset(ds)
    ds.transformation_pipeline.add_step("ifrs16_lease_liability", coerce("ifrs16_lease_liability", {
        "mapping": {"payment": "Payment", "periods": "Periods", "management_ibr": "IBR", "benchmark_ibr": "Benchmark"}}))
    assert [x["count"] for x in project_findings(p)] == [1]

    f.write_text("Lease,Monthly_Payment,Periods,IBR,Benchmark\nL1,12000,60,0.012,0.011\n")
    res = g.refresh(p, [ds.id])
    assert not res.ok and res.failed_dataset == "Leases" and res.failed_step == 1
    assert "column 'Payment' isn't in the data" in res.error
    # Nothing changed: the old data and its finding are still there.
    assert [x["count"] for x in project_findings(p)] == [1]


def _columns_of_kind(spec):
    return spec.get("type") in ("column", "list[column]")


@pytest.mark.parametrize("op_id", sorted(k for k, v in OPERATION_REGISTRY.items()
                                         if any(_columns_of_kind(s) for s in v.get("parameter_schema", {}).values())))
def test_every_operation_rejects_a_missing_column(op_id):
    """Sweep: each operation that takes a column fails, naming it, when the
    column isn't there - before any of its own code runs."""
    schema = OPERATION_REGISTRY[op_id]["parameter_schema"]
    key, spec = next((k, s) for k, s in schema.items() if _columns_of_kind(s))
    params = {key: ["no_such_column"] if spec["type"] == "list[column]" else "no_such_column"}
    with pytest.raises(StepInputError, match="no_such_column"):
        validate_step_inputs(pl.DataFrame({"a": [1, 2]}), op_id, params)


def test_role_mappings_are_checked_too():
    with pytest.raises(StepInputError, match="mapping for 'exposure'"):
        validate_step_inputs(pl.DataFrame({"DPD": [1]}), "ifrs9_staging",
                             {"mapping": {"dpd": "DPD", "exposure": "Balance"}})


@pytest.mark.parametrize("module,cls,method,args", [
    ("sox_service", "SoxService", "analyze_sod_conflicts", ("missing", "action", [])),
    ("ifrs16_service", "IFRS16Service", "calculate_lease_liability", ({"payment": "x"},)),
    ("ias2_service", "IAS2Service", "detect_nrv_writedowns", ({"cost": "x", "selling_price": "y"},)),
    ("ias37_service", "IAS37Service", "detect_provision_trend_breaks", ({"prior_year": "x", "current_year": "y"},)),
])
def test_services_called_directly_also_fail(module, cls, method, args):
    import importlib
    svc = getattr(importlib.import_module(f"caatmaster.services.{module}"), cls)()
    with pytest.raises(ValueError):
        getattr(svc, method)(pl.DataFrame({"action": ["a"]}), *args)


# ----------------------------------------------------------- deficiency 3

def test_no_setting_in_the_registry_is_silently_dropped():
    """Every setting an operation's form offers must reach its method."""
    src = inspect.getsource(DataProcessor.apply_operation)
    pairs = re.findall(r"operation_id == '([a-z0-9_]+)':\s*\n\s*return self\._call_mapped_method\(self\.([a-zA-Z0-9_]+)", src)
    handled_by_forms = {"right_dataset", "source_datasets"}     # resolved to frames before dispatch
    dp = DataProcessor()
    dropped = []
    for op_id, meth in pairs:
        method = getattr(dp, meth)
        for key in OPERATION_REGISTRY.get(op_id, {}).get("parameter_schema", {}):
            if key in handled_by_forms:
                continue
            # The engine's own mapper decides what reaches the method.
            if not dp._map_parameters_to_method(method, {key: object()}):
                dropped.append(f"{op_id}.{key}")
    assert dropped == []


def test_combine_debit_credit_uses_the_name_given():
    df = pl.DataFrame({"Debit": [100.0, 0.0], "Credit": [0.0, 100.0]})
    out = op("combine_debit_credit", {"debit_column": "Debit", "credit_column": "Credit", "output_column": "CY_Balance"}, df)
    assert "CY_Balance" in out.columns and "amount" not in out.columns


def test_map_column_values_keeps_the_source_and_unmapped_values():
    df = pl.DataFrame({"Account": ["Cash", "Loan", "Odd"]})
    out = op("map_column_values", {"column": "Account", "mapping": [{"from": "Cash", "to": "Assets"}, {"from": "Loan", "to": "Liabilities"}],
                                   "output_column": "Line"}, df)
    assert out["Account"].to_list() == ["Cash", "Loan", "Odd"]
    assert out["Line"].to_list() == ["Assets", "Liabilities", "Odd"]


def test_out_of_range_settings_are_rejected_with_a_hint():
    left = pl.DataFrame({"addr": ["9 Awolowo Road Ikoyi"]})
    with pytest.raises(StepInputError, match="between 0.0 and 1.0.*80% similar"):
        validate_step_inputs(left, "fuzzy_match_datasets", {"left_column": "addr", "threshold": 75})


def test_numeric_settings_can_read_project_parameters():
    df = pl.DataFrame({"a": [1]})
    out = validate_step_inputs(df, "tb_integrity_check", {"tolerance": "{{rounding}}", "_pipeline_parameters": {"rounding": 2}})
    assert out["tolerance"] == 2.0
    with pytest.raises(StepInputError, match="isn't a project parameter"):
        validate_step_inputs(df, "tb_integrity_check", {"tolerance": "{{nope}}"})


# ----------------------------------------------------------- deficiency 6

def test_blank_means_null_empty_or_spaces():
    from caatmaster.core.compliance_rule_library import apply_library
    je = pl.DataFrame({"amount": [10.0, 20.0, 30.0, 40.0], "entry_type": ["Manual"] * 4,
                       "description": ["Accrual", "", "   ", None]})
    res = {r["rule"]["id"]: r["result"] for r in apply_library(
        je, "period_end_je_risk", {"amount": "amount", "entry_type": "entry_type", "description": "description"})}
    assert res["missing_je_description"]["affected_count"] == 3
    kept = op("filter_rows", {"column": "description", "operator": "is_null"}, je)
    assert kept.height == 3


# ----------------------------------------------------------- deficiency 8

def _tb(imbalance=0.0):
    return pl.DataFrame({"Account": ["1000", "2000", "3000", "4000", "4000", None],
                         "Debit": [500.0 + imbalance, 0.0, 0.0, 0.0, 0.0, 0.0],
                         "Credit": [0.0, 200.0, 100.0, 100.0, 50.0, 50.0]})


def _project_with_step(df, op_id, params):
    p = Project(name="tb")
    ds = Dataset(name="TB", dataframe=df)
    ds.set_pipeline(TransformationPipeline(df))
    p.add_dataset(ds)
    ds.transformation_pipeline.add_step(op_id, coerce(op_id, params))
    return p, ds


def test_trial_balance_check_finds_imbalance_and_bad_codes():
    p, ds = _project_with_step(_tb(446_200), "tb_integrity_check",
                               {"debit_column": "Debit", "credit_column": "Credit", "account_column": "Account"})
    f = {x["column"]: x for x in project_findings(p)}
    assert f["__checks__"]["count"] == 3
    assert "nets to 446,200.00" in f["__checks__"]["detail"]
    out = ds.get_current_dataframe()
    assert out["tb_account_issue"].to_list() == [None, None, None, "account code appears more than once",
                                                  "account code appears more than once", "no account code"]


def test_balanced_trial_balance_has_no_check_finding():
    tb = pl.DataFrame({"Account": ["1", "2"], "Debit": [10.0, 0.0], "Credit": [0.0, 10.0]})
    p, _ = _project_with_step(tb, "tb_integrity_check", {"debit_column": "Debit", "credit_column": "Credit", "account_column": "Account"})
    assert [x for x in project_findings(p) if x["column"] == "__checks__"] == []


# ---------------------------------------------------------- deficiency 10

def test_gaps_in_prefixed_unsorted_numbering():
    ids = ["INV-01005", "INV-01001", "CN-007", "INV-01002", "INV-01002", "CN-004", "INV-01003", "", "MANUAL"]
    p, ds = _project_with_step(pl.DataFrame({"Doc": ids}), "audit_gap_analysis", {"id_column": "Doc"})
    out = ds.get_current_dataframe()
    gaps = dict(zip(out["Doc"], out["gaps_after_this"]))
    assert gaps["INV-01003"] == 1 and gaps["CN-004"] == 2          # 01004 missing; CN-005, 006 missing
    assert out.filter(pl.col("Doc") == "INV-01002")["gaps_after_this"].to_list() == [0, 0]
    assert out["Doc"].to_list() == ids                              # original order kept
    m = ds.transformation_pipeline.steps[0].metrics["gaps"]
    assert m["missing_numbers"] == 3 and m["unsequenced_ids"] == 2 and m["series"] == 2
    assert {(r["prefix"], r["from"], r["to"]) for r in m["ranges"]} == {("INV-", 1004, 1004), ("CN-", 5, 6)}


def test_gaps_in_plain_numbers_unsorted():
    df = pl.DataFrame({"n": [7, 1, 2, 5]})
    out = op("audit_gap_analysis", {"id_column": "n"}, df)
    assert dict(zip(out["n"], out["gaps_after_this"])) == {7: 0, 1: 0, 2: 2, 5: 1}


def test_identifier_columns_stay_text(tmp_path):
    from caatmaster.core.safe_import import read_delimited
    f = tmp_path / "tb.csv"
    f.write_text("Account_Code,Account_Name,CY_Balance,Items_Tested\n1000,Land,1850000,25\n2000,Payables,-968000,2\n")
    res = read_delimited(str(f))
    df = res.frame if hasattr(res, "frame") else res[0]
    assert df.schema["Account_Code"] == pl.Utf8 and df["Account_Code"].to_list() == ["1000", "2000"]
    assert df.schema["CY_Balance"].is_numeric() and df.schema["Items_Tested"].is_numeric()


def test_gap_analysis_treats_a_far_jump_as_a_new_range():
    df = pl.DataFrame({"id": ["JV-00001", "JV-00002", "JV-00004", "JV-90000", "JV-90001"]})
    sink = {}
    out = DataProcessor().apply_operation(df, "audit_gap_analysis", {"id_column": "id", "_metrics_sink": sink})
    assert out["gaps_after_this"].to_list() == [0, 1, 0, 0, 0]
    assert sink["gaps"]["missing_numbers"] == 1 and sink["gaps"]["new_ranges"][0]["starts_at"] == 90000
    out = DataProcessor().apply_operation(df, "audit_gap_analysis", {"id_column": "id", "new_range_after": 0})
    assert out["gaps_after_this"].to_list() == [0, 1, 89995, 0, 0]
