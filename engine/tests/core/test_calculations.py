"""Batch 2 of the specialised-workflow review: the calculations an auditor
relies on are right, and say what they did. Hand-checked figures."""
import datetime as dt
import math

import polars as pl
import pytest

from caatmaster.core.data_processor import DataProcessor, StepInputError


def run(op, df, sink=None, **params):
    if sink is not None:
        params["_metrics_sink"] = sink
    return DataProcessor().apply_operation(df, op, params)


# ------------------------------------------------------------------ IFRS 9
LOANS = pl.DataFrame({
    "id": ["A", "B", "C"], "ead": [1000.0, 1000.0, 1000.0], "lgd": [0.5, 0.5, 0.5],
    "pd12": [0.02, 0.02, 0.02], "pd_life": [0.10, 0.10, 0.10], "dpd": [0, 45, 120],
})


def staging(**extra):
    mapping = {"exposure": "ead", "lgd": "lgd", "pd": "pd12", "dpd": "dpd"}
    mapping.update(extra)
    return run("ifrs9_staging", LOANS, mapping=mapping, thresholds={"stage2_threshold": 30, "stage3_threshold": 90})


def test_ifrs9_stage2_uses_lifetime_pd():
    out = staging(lifetime_pd="pd_life")
    ecl = dict(zip(out["id"], out["ifrs9_ecl_amount"]))
    assert ecl["A"] == pytest.approx(1000 * 0.5 * 0.02)     # 12-month
    assert ecl["B"] == pytest.approx(1000 * 0.5 * 0.10)     # lifetime, not 12-month
    assert ecl["C"] == pytest.approx(1000 * 0.5 * 1.0)      # credit-impaired
    assert list(out["ifrs9_ecl_basis"])[1].lower().startswith("lifetime")


def test_ifrs9_stage2_without_lifetime_pd_is_an_error():
    with pytest.raises(ValueError, match="(?i)lifetime"):
        staging()


def test_ifrs9_lifetime_pd_from_term():
    df = LOANS.with_columns(pl.lit(3.0).alias("term"))
    mapping = {"exposure": "ead", "lgd": "lgd", "pd": "pd12", "dpd": "dpd", "remaining_term_years": "term"}
    out = run("ifrs9_staging", df, mapping=mapping, thresholds={"stage2_threshold": 30, "stage3_threshold": 90})
    b = out.filter(pl.col("id") == "B")
    assert b["ifrs9_pd_applied"][0] == pytest.approx(1 - 0.98 ** 3)


def test_provision_matrix_and_booked_check():
    df = pl.DataFrame({"amt": [100.0, 200.0, 300.0, 400.0], "dpd": [0, 10, 75, 200]})
    buckets = [{"label": "Current", "max_days": 0, "loss_rate_pct": 1},
               {"label": "1-30", "max_days": 30, "loss_rate_pct": 5},
               {"label": "31-90", "max_days": 90, "loss_rate_pct": 20},
               {"label": "Over 90", "max_days": None, "loss_rate_pct": 50}]
    sink = {}
    out = run("ifrs9_provision_matrix", df, sink, mapping={"amount": "amt", "dpd": "dpd"}, buckets=buckets,
              booked_allowance=200.0, tolerance_pct=5)
    assert list(out["ifrs9_bucket"]) == ["Current", "1-30", "31-90", "Over 90"]
    expected = 1 + 10 + 60 + 200
    assert out["ifrs9_ecl_amount"].sum() == pytest.approx(expected)
    checks = sink["checks"]
    assert checks and checks[0]["passed"] is False           # 200 booked vs 271 required


def test_provision_matrix_forward_looking():
    df = pl.DataFrame({"amt": [1000.0], "dpd": [0]})
    out = run("ifrs9_provision_matrix", df, mapping={"amount": "amt", "dpd": "dpd"},
              buckets=[{"label": "All", "max_days": None, "loss_rate_pct": 2}], forward_looking_adjustment_pct=10)
    assert out["ifrs9_ecl_amount"][0] == pytest.approx(22.0)


# ---------------------------------------------------------------- sampling
def test_poisson_factors():
    from caatmaster.services.audit_sampling import poisson_factor
    assert poisson_factor(0, 95) == pytest.approx(3.00, abs=0.01)
    assert poisson_factor(1, 95) == pytest.approx(4.75, abs=0.01)


def test_attribute_udl_zero_of_59():
    from caatmaster.services.audit_sampling import upper_deviation_limit
    assert upper_deviation_limit(0, 59, 95) == pytest.approx(0.05, abs=0.002)


def test_mus_evaluation_hand_check():
    # Population 1,000,000; 100 items -> interval 10,000. One item of
    # 5,000 book / 4,000 audited: tainting 20%, projected 2,000.
    # Top stratum item (book 50,000, audited 49,000): 1,000 exact.
    # UML = 1,000 + BP 3.0*10,000 + projected 2,000 + incremental (4.75-3.0-1)*2,000
    df = pl.DataFrame({"book": [5000.0, 50000.0] + [1000.0] * 98,
                       "audit": [4000.0, 49000.0] + [1000.0] * 98})
    sink = {}
    out = run("sample_evaluation_mus", df, sink, book_column="book", audited_column="audit",
              population_book_value=1_000_000, sample_size=100, confidence_pct=95, tolerable_misstatement=50_000)
    m = sink["sample_evaluation"]["overstatement"]
    incr = (4.7439 - 3.0 - 1) * 2000
    assert m["upper_misstatement_limit"] == pytest.approx(1000 + 30_000 + 2000 + incr, rel=1e-3)
    assert out["mus_top_stratum"].sum() == 1
    assert sink["checks"][0]["passed"] is True


def test_attribute_evaluation_fails_above_tolerable():
    df = pl.DataFrame({"dev": ["yes"] * 3 + ["no"] * 57})
    sink = {}
    run("sample_evaluation_attributes", df, sink, deviation_column="dev", confidence_pct=95, tolerable_rate_pct=5)
    assert sink["checks"][0]["passed"] is False


def test_classical_refuses_mus_selection():
    df = pl.DataFrame({"book": [1.0], "audit": [1.0]})
    with pytest.raises(ValueError, match="(?i)monetary"):
        run("sample_evaluation_cvs", df, book_column="book", audited_column="audit",
            population_book_total=100.0, population_size=100, selection_method="monetary_unit")


# --------------------------------------------------------------------- SoD
LOG = pl.DataFrame({
    "user": ["u1", "u1", "u2", "u2", "u3", "u3"],
    "action": ["Create Vendor", "Approve Payment"] * 3,
    "vendor": ["V1", "V1", "V1", "V2", "V3", "V3"],
    "date": [dt.date(2026, 1, 1), dt.date(2026, 1, 3), dt.date(2026, 1, 1), dt.date(2026, 1, 2),
             dt.date(2026, 1, 1), dt.date(2026, 3, 1)],
})
RULE = [{"roles": ["Create Vendor", "Approve Payment"], "severity": "High"}]


def test_sod_same_object_only():
    out = run("sox_sod_analysis", LOG, user_column="user", action_column="action", conflicts=RULE,
              object_column="vendor")
    assert set(out.filter("sod_conflict_found")["user"]) == {"u1", "u3"}   # u2 touched different vendors


def test_sod_within_window():
    sink = {}
    out = run("sox_sod_analysis", LOG, sink, user_column="user", action_column="action", conflicts=RULE,
              object_column="vendor", date_column="date", window_days=7)
    assert set(out.filter("sod_conflict_found")["user"]) == {"u1"}          # u3's were two months apart
    assert sink["sod"]["open"] == 1


def test_sod_mitigated():
    out = run("sox_sod_analysis", LOG, user_column="user", action_column="action", conflicts=RULE,
              mitigations=[{"user": "u1", "conflict": "", "reference": "C-12 payment review"}])
    u1 = out.filter(pl.col("user") == "u1")
    assert not u1["sod_conflict_found"].any() and u1["sod_mitigated"].all()
    assert u1["sod_mitigation"][0] == "C-12 payment review"
    assert out.filter(pl.col("user") == "u2")["sod_conflict_found"].all()


# ------------------------------------------------------ analytical procedures
AP = pl.DataFrame({"acct": ["Rent", "Wages", "Power"], "cy": [120.0, 560.0, 90.0],
                   "py": [100.0, 500.0, 60.0], "py2": [90.0, 450.0, 60.0]})


def test_ap_prior_year_with_param_threshold():
    sink = {}
    out = run("analytical_expectation", AP, sink, actual_column="cy", method="prior_year",
              comparison_columns=["py"], threshold_amount="{{performance_materiality}}",
              account_column="acct", _pipeline_parameters={"performance_materiality": 25})
    assert list(out["ap_exceeds_threshold"]) == [False, True, True]
    assert sink["analytical"]["accounts"] == ["Wages", "Power"]
    assert sink["checks"][0]["passed"] is False


def test_ap_trend_and_smaller_threshold():
    out = run("analytical_expectation", AP, actual_column="cy", method="trend",
              comparison_columns=["py2", "py"], threshold_amount=100, threshold_pct=5)
    assert list(out["ap_expectation"]) == [110.0, 550.0, 60.0]
    assert list(out["ap_threshold"]) == [5.5, 27.5, 3.0]
    assert list(out["ap_exceeds_threshold"]) == [True, False, True]


def test_ap_needs_a_threshold():
    with pytest.raises(ValueError, match="threshold"):
        run("analytical_expectation", AP, actual_column="cy", method="average", comparison_columns=["py", "py2"])


def test_materiality():
    from caatmaster.services.analytical_procedures import compute_materiality
    m = compute_materiality("profit_before_tax", 2_000_000, 5, 75, 5, rounding=1000)
    assert (m["materiality"], m["performance_materiality"], m["clearly_trivial"]) == (100_000, 75_000, 5_000)
    assert not m["notes"]
    assert compute_materiality("revenue", 1e7, 3)["notes"]                 # outside the usual range


# ------------------------------------------------------------------ IFRS 16
def test_ifrs16_advance_and_booked():
    df = pl.DataFrame({"pay": [100.0], "n": [3.0], "ibr": [0.1], "booked": [248.69]})
    m = {"payment": "pay", "periods": "n", "management_ibr": "ibr", "booked_liability": "booked"}
    arrears = run("ifrs16_lease_liability", df, mapping=m)
    assert arrears["ifrs16_lease_liability"][0] == pytest.approx(248.685, abs=0.01)
    assert arrears["ifrs16_booked_flag"][0] is False
    sink = {}
    adv = run("ifrs16_lease_liability", df, sink, mapping=m, payment_timing="advance")
    assert adv["ifrs16_lease_liability"][0] == pytest.approx(273.554, abs=0.01)
    assert adv["ifrs16_booked_flag"][0] is True and sink["checks"][0]["passed"] is False


# ------------------------------------------------------------------ ageing
def test_ageing_labels_whole_days():
    df = pl.DataFrame({"d": [dt.date(2026, 1, 31), dt.date(2026, 1, 1), dt.date(2025, 9, 1)]})
    out = run("aging_analysis", df, date_column="d", as_of_date="2026-01-31", boundaries=[0.0, 30.0, 60.0, 90.0])
    assert set(out["_age_bucket"].cast(pl.Utf8)) == {"Not yet due", "1–30 days", "Over 90 days"}
