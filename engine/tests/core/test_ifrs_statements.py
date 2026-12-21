"""Batch 3: deterministic IFRS mapping, statements, consolidation and
disclosure agreement. No AI: every suggestion comes from fixed rules."""
import polars as pl
import pytest

from caatmaster.core import ifrs_statements as fs
from caatmaster.core.data_processor import DataProcessor

# Debit +, credit -. Nets to zero; profit = 1,000 - 600 - 150 - 50 = 200.
TB = pl.DataFrame({
    "code": ["1000", "1100", "1200", "1500", "2000", "2100", "3000", "3100", "4000", "5000", "6100", "7000"],
    "name": ["Property, plant and equipment", "Trade receivables", "Cash at bank", "Inventory - finished goods",
             "Trade payables", "Term loan - non-current", "Share capital", "Retained earnings",
             "Sales revenue", "Cost of sales", "Salaries and wages", "Interest expense"],
    "cy": [800.0, 300.0, 150.0, 250.0, -200.0, -400.0, -500.0, -200.0, -1000.0, 600.0, 150.0, 50.0],
    "py": [700.0, 250.0, 100.0, 200.0, -180.0, -450.0, -500.0, -120.0, -800.0, 500.0, 120.0, 180.0],
})
APPROVED = {"1000": "ppe", "1100": "trade_receivables", "1200": "cash", "1500": "inventories",
            "2000": "trade_payables", "2100": "borrowings_nc", "3000": "share_capital",
            "3100": "retained_earnings", "4000": "revenue", "5000": "cost_of_sales",
            "6100": "administrative_expenses", "7000": "finance_costs"}


def run(op, df, sink=None, **params):
    if sink is not None:
        params["_metrics_sink"] = sink
    return DataProcessor().apply_operation(df, op, params)


def test_suggestions_match_approved_for_plain_names():
    rows = fs.suggest_mapping(TB, "code", "name", "cy")
    got = {r["account"]: fs.resolve_line_item(r["line_item"]) for r in rows}
    assert got == APPROVED
    assert all(r["reason"] for r in rows)


def test_suggestion_reasons_and_confidence():
    s = fs.suggest("Trade receivables", -50.0)           # credit balance on an asset line
    assert s["line_item"] == "trade_receivables" and "credit balance" in s["reason"] and s["confidence"] != "high"
    assert fs.suggest("Bank overdraft")["line_item"] == "borrowings_c"
    assert fs.suggest("Lease liability - current")["line_item"] == "lease_liabilities_c"
    loan = fs.suggest("Bank loan")
    assert loan["line_item"] == "borrowings_nc" and "maturity" in loan["reason"]
    assert fs.suggest("Zebra crossing fund")["line_item"] is None


def test_suggestions_are_deterministic():
    assert fs.suggest_mapping(TB, "code", "name", "cy") == fs.suggest_mapping(TB, "code", "name", "cy")


def test_mapping_uses_only_approved_and_reports_the_rest():
    partial = {k: v for k, v in APPROVED.items() if k != "7000"}
    sink = {}
    out = run("ifrs_map_accounts", TB, sink, account_column="code", name_column="name", balance_column="cy", mapping=partial)
    row = out.filter(pl.col("code") == "7000")
    assert row["ifrs_line_key"][0] is None and row["ifrs_mapping_status"][0] == "unmapped"
    assert row["ifrs_suggestion"][0] == "Finance costs"          # suggested, not applied
    assert sink["checks"][0]["passed"] is False and sink["ifrs_mapping"]["unmapped_amount"] == 50.0


def test_mapping_accepts_labels_and_rejects_unknown_items():
    m = dict(APPROVED, **{"1000": "Property, plant and equipment"})
    out = run("ifrs_map_accounts", TB, account_column="code", balance_column="cy", mapping=m)
    assert out.filter(pl.col("code") == "1000")["ifrs_line_key"][0] == "ppe"
    with pytest.raises(ValueError, match="not IFRS line items"):
        run("ifrs_map_accounts", TB, account_column="code", balance_column="cy", mapping={"1000": "Fixed stuff"})


def test_statements_balance_with_comparatives():
    mapped = run("ifrs_map_accounts", TB, account_column="code", name_column="name", balance_column="cy", mapping=APPROVED)
    sink = {}
    st = run("ifrs_financial_statements", mapped, sink, balance_column="cy", prior_balance_column="py")
    line = {r["line"]: (r["current_year"], r["prior_year"]) for r in st.iter_rows(named=True)}
    assert line["Revenue"] == (1000.0, 800.0)
    assert line["Gross profit"] == (400.0, 300.0)
    assert line["Operating profit"] == (250.0, 180.0)
    assert line["Profit for the year"] == (200.0, 0.0)
    assert line["Total assets"] == (1500.0, 1250.0)
    assert line["Total equity and liabilities"] == (1500.0, 1250.0)
    assert all(c["passed"] for c in sink["checks"])


def test_statements_need_mapping_first():
    with pytest.raises(ValueError, match="map the accounts first"):
        run("ifrs_financial_statements", TB, balance_column="cy")


def test_unbalanced_statement_is_reported():
    bad = TB.with_columns(pl.when(pl.col("code") == "1200").then(160.0).otherwise(pl.col("cy")).alias("cy"))
    mapped = run("ifrs_map_accounts", bad, account_column="code", balance_column="cy", mapping=APPROVED)
    sink = {}
    run("ifrs_financial_statements", mapped, sink, balance_column="cy")
    assert sink["checks"][0]["passed"] is False


GROUP = pl.DataFrame({
    "entity": ["P", "P", "P", "S", "S", "S"],
    "code": ["1300", "3000", "1200", "2300", "3000", "1200"],
    "name": ["Due from S", "Share capital", "Cash", "Due to P", "Share capital", "Cash"],
    "bal": [100.0, -300.0, 200.0, -100.0, -50.0, 150.0],
})


def test_consolidation_with_eliminations():
    sink = {}
    out = run("ifrs_consolidate", GROUP, sink, entity_column="entity", account_column="code", name_column="name",
              balance_column="bal", eliminations=[{"description": "IC balance", "account": "1300", "amount": -100},
                                                  {"description": "IC balance", "account": "2300", "amount": 100}],
              intercompany_accounts=["1300", "2300"])
    c = dict(zip(out["code"], out["consolidated"]))
    assert c["1300"] == 0 and c["2300"] == 0 and c["1200"] == 350.0
    assert all(ch["passed"] for ch in sink["checks"])


def test_consolidation_flags_uncleared_intercompany_and_unbalanced_eliminations():
    sink = {}
    out = run("ifrs_consolidate", GROUP, sink, entity_column="entity", account_column="code", balance_column="bal",
              eliminations=[{"description": "half done", "account": "1300", "amount": -100}],
              intercompany_accounts="1300, 2300".split(", "))
    checks = {ch["name"]: ch["passed"] for ch in sink["checks"]}
    assert checks["Elimination entries net to zero"] is False
    assert checks["Intercompany accounts cleared"] is False
    assert out.filter(pl.col("code") == "2300")["consolidation_issue"][0] == "intercompany balance not eliminated"


def test_disclosure_agreement():
    mapped = run("ifrs_map_accounts", TB, account_column="code", balance_column="cy", mapping=APPROVED)
    st = run("ifrs_financial_statements", mapped, balance_column="cy", prior_balance_column="py")
    sink = {}
    out = run("ifrs_disclosure_agreement", st, sink, disclosed=[
        {"line": "Revenue", "period": "CY", "amount": "1,000"},
        {"line": "Total assets", "period": "PY", "amount": "1,260"},
        {"line": "Goodwill", "period": "CY", "amount": "5"}])
    flagged = out.filter("disclosure_flag")["line"].to_list()
    assert flagged == ["Total assets"]
    assert [c["passed"] for c in sink["checks"]] == [False, False]      # difference, and Goodwill not in statements


def test_form_round_trip_for_mapping():
    from caatmaster.services import operation_forms as of
    params = of.coerce("ifrs_map_accounts", {"account_column": "code", "balance_column": "cy",
                                             "mapping": [{"account": "1000", "line_item": "Property, plant and equipment"},
                                                         {"account": "1100", "line_item": ""}]})
    assert params["mapping"] == {"1000": "ppe"}


def test_contra_accounts_do_not_flag_but_wrong_side_lines_do():
    tb = pl.DataFrame({"code": ["1", "2", "3", "4"], "cy": [1000.0, -300.0, -50.0, -650.0]})
    m = {"1": "ppe", "2": "ppe", "3": "trade_receivables", "4": "share_capital"}
    sink = {}
    out = run("ifrs_map_accounts", tb, sink, account_column="code", balance_column="cy", mapping=m)
    flags = dict(zip(out["code"], out["ifrs_mapping_issue_flag"]))
    assert flags == {"1": False, "2": False, "3": True, "4": False}      # accumulated depreciation is fine
    assert sink["checks"][1]["passed"] is False
    assert fs.suggest("Accumulated depreciation", -300.0)["confidence"] == "high"


@pytest.mark.parametrize("name,item", [
    ("Impairment of trade receivables", "impairment_financial_assets"),
    ("Allowance for expected credit losses", "trade_receivables"),
    ("Provision for doubtful debts", "trade_receivables"),
    ("Doubtful debts expense", "impairment_financial_assets"),
    ("Deferred tax expense", "income_tax"),
    ("Interest on lease liabilities", "finance_costs"),
    ("VAT payable", "trade_payables"),
    ("Accrued income", "contract_assets"),
    ("Bank loan", "borrowings_nc"),
    ("Revenue reserve", "retained_earnings"),
    ("Cost of sales", "cost_of_sales"),
    ("Factory overheads", "cost_of_sales"),
    ("Sales returns and discounts", "revenue"),
])
def test_specific_wording_wins(name, item):
    assert fs.suggest(name)["line_item"] == item


def test_consolidation_guards_its_columns():
    out = run("ifrs_consolidate", GROUP, entity_column="entity", account_column="code", name_column="entity", balance_column="bal")
    assert "consolidated" in out.columns
    with pytest.raises(ValueError, match="three different columns"):
        run("ifrs_consolidate", GROUP, entity_column="code", account_column="code", balance_column="bal")
    many = pl.DataFrame({"e": [str(i) for i in range(150)], "a": ["1"] * 150, "b": [0.0] * 150})
    with pytest.raises(ValueError, match="100 entities"):
        run("ifrs_consolidate", many, entity_column="e", account_column="a", balance_column="b")


def test_contra_revenue_is_not_marked_down_for_its_debit():
    assert fs.suggest("Sales returns and discounts", 212.0)["confidence"] == "high"
