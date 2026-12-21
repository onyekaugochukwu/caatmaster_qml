"""Batch 4a: engine features the app couldn't reach are now steps with
forms; the TB check rolls retained earnings forward; Altman Z never guesses."""
import polars as pl
import pytest

from caatmaster.core.data_processor import DataProcessor
from caatmaster.core.operation_registry import OPERATION_REGISTRY
from caatmaster.services import operation_forms as of


def run(op, df, sink=None, **params):
    if sink is not None:
        params["_metrics_sink"] = sink
    return DataProcessor().apply_operation(df, op, params)


JE = pl.DataFrame({"amt": [60000.0, 100.0, 70000.0, 5.0], "src": ["Manual", "Manual", "System", "Manual"],
                   "desc": ["Accrual", "  ", "Sales", None], "ref": ["J1", "J2", "J3", "J4"]})


def test_every_rule_library_is_a_step_with_a_form():
    from caatmaster.core.compliance_rule_library import RULE_LIBRARIES
    for lib in RULE_LIBRARIES:
        op = f"rules_{lib}"
        assert op in OPERATION_REGISTRY
        kinds = {f["key"]: f["kind"] for f in of.fields(op)}
        assert kinds["mapping"] == "roles"


def test_je_library_finds_blanks_and_large_manual_entries():
    sink = {}
    out = run("rules_period_end_je_risk", JE, sink, mapping={"amount": "amt", "entry_type": "src", "description": "desc",
                                                            "reference": "ref"}, params={"threshold": 50000})
    assert out["rule_large_manual_entry"].to_list() == [True, False, False, False]
    assert out["rule_missing_je_description"].to_list() == [False, True, False, True]   # spaces and null are blank
    assert out["rule_hits"].to_list() == [1, 1, 0, 1]
    assert all(c["passed"] is False for c in sink["checks"])


def test_unmapped_rule_is_reported_not_skipped():
    sink = {}
    out = run("rules_period_end_je_risk", JE, sink, mapping={"description": "desc"})
    assert out["rule_large_manual_entry"].null_count() == 4
    assert any("not run" in c["name"] and not c["passed"] for c in sink["checks"])


def test_rule_library_form_coerces_text_thresholds():
    p = of.coerce("rules_period_end_je_risk", {"mapping": {"amount": "amt"}, "params": {"threshold": "50,000", "manual_label": "MAN"}})
    assert p["params"] == {"threshold": 50000.0, "manual_label": "MAN"}


FIN = pl.DataFrame({"ca": [500.0], "cl": [300.0], "ta": [2000.0], "re": [400.0], "ebit": [150.0],
                    "eq": [900.0], "tl": [1100.0], "rev": [2500.0]})
M = {"current_assets": "ca", "current_liabilities": "cl", "total_assets": "ta", "retained_earnings": "re",
     "ebit": "ebit", "total_equity": "eq", "total_liabilities": "tl", "revenue": "rev"}


def test_altman_private_hand_check():
    out = run("altman_z_score", FIN, mapping=M, model="private")
    z = 0.717 * 0.1 + 0.847 * 0.2 + 3.107 * 0.075 + 0.420 * (900 / 1100) + 0.998 * 1.25
    assert out["altman_z_score"][0] == pytest.approx(z, abs=0.001)
    assert out["z_score_zone"][0] == "Grey Zone"


def test_altman_refuses_to_guess():
    with pytest.raises(ValueError, match="retained earnings"):
        run("altman_z_score", FIN, mapping={k: v for k, v in M.items() if k != "retained_earnings"})
    with pytest.raises(ValueError, match="market value of equity"):
        run("altman_z_score", FIN, mapping=M, model="public")


def test_vertical_and_horizontal():
    df = pl.DataFrame({"yr": [2025, 2024], "rev": [200.0, 100.0], "cost": [150.0, 60.0]})
    v = run("vertical_analysis", df, base_column="rev", columns=["cost"])
    assert v["v_perc_cost"].to_list() == [75.0, 60.0]
    h = run("horizontal_analysis", df, period_column="yr", columns=["rev"])
    assert h["h_trend_rev"].to_list() == [None, 100.0]


TB = pl.DataFrame({"code": ["3100", "4000", "6000", "1000", "2000", "3200"],
                   "cy": [-500.0, -900.0, 600.0, 1400.0, -600.0, 0.0],
                   "py": [-300.0, -700.0, 450.0, 1200.0, -700.0, 50.0]})


def test_retained_earnings_roll_forward():
    sink = {}
    # Expected opening RE = -300 (PY RE) + -250 (PY result) + 50 (dividends) = -500
    run("tb_integrity_check", TB, sink, balance_column="cy", prior_balance_column="py", account_column="code",
        retained_earnings_accounts=["3100"], profit_and_loss_prefixes=["4", "5", "6"], dividend_accounts=["3200"])
    rf = [c for c in sink["checks"] if c["name"].startswith("Retained earnings")][0]
    assert rf["passed"] is True
    sink = {}
    run("tb_integrity_check", TB, sink, balance_column="cy", prior_balance_column="py", account_column="code",
        retained_earnings_accounts=["3100"], profit_and_loss_prefixes=["4", "5", "6"])
    rf = [c for c in sink["checks"] if c["name"].startswith("Retained earnings")][0]
    assert rf["passed"] is False and "50.00" in rf["detail"]


def test_library_with_no_runnable_rule_is_an_error():
    with pytest.raises(ValueError, match="no rule can run"):
        run("rules_period_end_je_risk", JE, mapping={"reference": "ref"})


def test_rule_threshold_reads_project_parameter():
    out = run("rules_period_end_je_risk", JE, mapping={"amount": "amt", "entry_type": "src"},
              params={"threshold": "{{performance_materiality}}", "manual_label": "Manual"},
              _pipeline_parameters={"performance_materiality": 65000})
    assert out["rule_large_manual_entry"].to_list() == [False, False, False, False]
    with pytest.raises(ValueError, match="isn't a project parameter"):
        run("rules_period_end_je_risk", JE, mapping={"amount": "amt", "entry_type": "src"},
            params={"threshold": "{{nope}}"})
    with pytest.raises(ValueError, match="must be a number"):
        run("rules_period_end_je_risk", JE, mapping={"amount": "amt", "entry_type": "src"}, params={"threshold": "lots"})


def test_derived_dataset_keeps_its_checks():
    from caatmaster.services.operation_forms import run as form_run
    tb = pl.DataFrame({"code": ["1", "2"], "cy": [100.0, -90.0], "k": ["cash", "share_capital"]})
    m = {}
    form_run("ifrs_financial_statements", {"balance_column": "cy"}, tb.rename({"k": "ifrs_line_key"}), metrics=m)
    assert any(c["name"].startswith("Statement of financial position balances") and not c["passed"] for c in m["checks"])
