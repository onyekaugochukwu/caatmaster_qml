"""Batch 4b: SOX control evaluation and ISA workflows. Deterministic rules,
hand-checked outcomes."""
import polars as pl
import pytest

from caatmaster.core.data_processor import DataProcessor


def run(op, df, sink=None, **params):
    if sink is not None:
        params["_metrics_sink"] = sink
    return DataProcessor().apply_operation(df, op, params)


RCM = pl.DataFrame({
    "id": ["C1", "C2", "C3", "C4", "C5", "C6", "C7"],
    "freq": ["Daily", "Monthly", "Quarterly", "Daily", "Weekly", "Annual", "Fortnightly"],
    "n": [25, 2, 2, 25, 3, 1, 5], "dev": [0, 1, 0, 2, 0, 1, 0],
    "mag": [None, 120_000.0, None, 40_000.0, None, 5_000.0, None],
    "like": [None, "reasonably possible", None, "probable", None, "remote", None],
    "comp": [None, "no", None, "no", None, None, None],
    "acct": ["Revenue", "Revenue", "Payroll", "Revenue", "Payroll", "Cash", "Cash"],
})
MAP = {"control_id": "id", "frequency": "freq", "tested": "n", "deviations": "dev", "potential_misstatement": "mag",
       "likelihood": "like", "compensating_control": "comp", "group": "acct"}


def test_control_evaluation_levels_and_aggregation():
    sink = {}
    out = run("sox_control_evaluation", RCM, sink, mapping=MAP, materiality=100_000, significant_threshold=30_000)
    r = {row["id"]: row for row in out.iter_rows(named=True)}
    assert r["C1"]["sox_conclusion"] == "Effective"
    assert r["C2"]["sox_deficiency_level"] == "Material weakness"
    assert r["C3"]["sox_conclusion"] == "Effective"
    assert r["C4"]["sox_deficiency_level"] == "Significant deficiency"
    assert r["C5"]["sox_conclusion"] == "Not concluded"                 # weekly needs 5
    assert r["C6"]["sox_deficiency_level"] == "Deficiency"              # remote
    assert r["C7"]["sox_conclusion"] == "Not concluded" and "not recognised" in r["C7"]["sox_rationale"]
    assert r["C4"]["sox_aggregate_level"] == "Material weakness"         # revenue: 160,000 in aggregate
    checks = {c["name"]: c["passed"] for c in sink["checks"]}
    assert checks == {"Every control tested to the required sample": False, "No material weakness": False,
                      "No significant deficiency": False}


def test_compensating_control_lowers_one_level_and_params_resolve():
    df = RCM.filter(pl.col("id") == "C2").with_columns(pl.lit("yes").alias("comp"))
    out = run("sox_control_evaluation", df, mapping=MAP, materiality="{{materiality}}",
              significant_threshold="{{performance_materiality}}",
              _pipeline_parameters={"materiality": 100_000, "performance_materiality": 75_000})
    assert out["sox_deficiency_level"][0] == "Significant deficiency"


def test_unassessed_magnitude_stays_a_deficiency_and_says_so():
    df = RCM.filter(pl.col("id") == "C2").with_columns(pl.lit(None, pl.Float64).alias("mag"))
    out = run("sox_control_evaluation", df, mapping=MAP, materiality=100_000, significant_threshold=30_000)
    assert out["sox_deficiency_level"][0] == "Deficiency" and "not assessed" in out["sox_rationale"][0]
    assert out["sox_attention_flag"][0] is True


CONF = pl.DataFrame({
    "party": ["A Ltd", "B Plc", "C Inc", "D Co", "E Ltd"],
    "book": [1000.0, 2000.0, 1500.0, 800.0, 300.0],
    "conf": [1000.0, 1800.0, 1300.0, None, None],
    "sent": ["2027-01-05"] * 4 + [None],
    "recon": [None, 200.0, 50.0, None, None],
})


def test_confirmations():
    sink = {}
    out = run("isa505_confirmations", CONF, sink, mapping={"party": "party", "book_balance": "book", "confirmed_amount": "conf",
                                                           "sent_date": "sent", "reconciling_items": "recon"},
              as_of_date="2027-02-01", population_total=10_000, letter_template="Dear {party}, please confirm {balance} at {date}.")
    assert out["conf_status"].to_list() == ["Agreed", "Agreed after reconciling items", "Exception",
                                            "No reply: chase or alternative procedures", "Not sent"]
    assert out["conf_unexplained_difference"][2] == 150.0
    assert out["conf_request"][1] == "Dear B Plc, please confirm 2,000.00 at 2027-02-01."
    assert sink["confirmations"]["coverage_of_population_pct"] == 30.0
    assert [c["passed"] for c in sink["checks"]] == [False, False]


def test_related_parties():
    tx = pl.DataFrame({"vendor": ["ACME NIGERIA LIMITED", "Acme Nigeria Ltd.", "Bolt & Sons", "Other Co"],
                       "tin": ["999", None, "12-34", None], "amt": [100.0, 50.0, 70.0, 10.0]})
    sink = {}
    out = run("isa550_related_parties", tx, sink, name_column="vendor", identifier_column="tin", amount_column="amt",
              parties=[{"name": "Acme Nigeria Limited", "identifier": "", "relationship": "Director's company"},
                       {"name": "Unrelated name", "identifier": "12-34", "relationship": "Subsidiary"}])
    assert out["rp_match"].to_list() == [True, True, True, False]
    assert out["rp_match_basis"].to_list() == ["name", "name", "identifier", None]
    assert sink["related_parties"]["by_party"]["Acme Nigeria Limited"]["amount"] == 150.0


def test_subsequent_events():
    tx = pl.DataFrame({"d": ["2026-12-30", "2027-01-10", "2027-01-15", "2027-03-01", "2027-01-20"],
                       "amt": [9e6, 2e6, -500.0, 5e6, 100.0],
                       "desc": ["sale", "sale", "Credit note for Dec invoice", "sale", "office"],
                       "orig": [None, None, "2026-12-20", None, None]})
    sink = {}
    out = run("isa560_subsequent_events", tx, sink, date_column="d", year_end="2026-12-31", review_to="2027-02-28",
              amount_column="amt", threshold=1e6, description_column="desc", related_date_column="orig")
    assert out["se_flag"].to_list() == [False, True, True, False, False]
    assert out["se_indicator"][2].startswith("may be adjusting")


def test_group_scoping():
    comp = pl.DataFrame({"c": ["Parent", "Sub A", "Sub B", "Sub C", "Sub D"],
                         "rev": [500.0, 200.0, 120.0, 100.0, 80.0], "assets": [800.0, 50.0, 60.0, 50.0, 40.0]})
    sink = {}
    out = run("isa600_group_scoping", comp, sink, component_column="c", measure_columns=["rev", "assets"],
              group_materiality=1000, coverage_target_pct=80)
    assert out["component_scope"].to_list() == ["Significant (size)", "Significant (size)", "Proposed for coverage",
                                                 "Analytical review only", "Analytical review only"]
    assert out["component_materiality"][0] == 600.0
    assert sink["checks"][0]["passed"] is True
