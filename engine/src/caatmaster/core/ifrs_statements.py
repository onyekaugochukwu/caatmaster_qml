"""IFRS financial statements from a trial balance - deterministic.

1. Mapping. Every account is mapped to an IFRS line item (IAS 1 minimum
   line items, plus the usual sub-lines). The engine SUGGESTS a line item
   from the account name with fixed keyword rules, each suggestion with its
   reason and a confidence; only mappings the auditor approved are used.
   An account without an approved mapping is reported, never guessed.
2. Statements. Approved line items roll up into the statement of financial
   position and the statement of profit or loss, current and prior year,
   with subtotals and checks (the SFP balances, nothing unmapped, every
   balance on the side its line item expects).
3. Consolidation. Entity trial balances add up, elimination entries are
   applied and checked (they net to zero; intercompany accounts are
   cleared).
4. Disclosure agreement. Figures in the notes or the draft accounts are
   agreed to the built statements.

Sign convention: trial balance amounts are debit-positive, credit-negative.
Statements present assets, liabilities, equity and income as positive and
expenses as negative, so each subtotal is a plain sum.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import polars as pl

SFP, PL = "Statement of financial position", "Statement of profit or loss"

# key, label, statement, section, normal balance (debit/credit/either)
_T: List[Tuple[str, str, str, str, str]] = [
    ("ppe", "Property, plant and equipment", SFP, "Non-current assets", "debit"),
    ("right_of_use_assets", "Right-of-use assets", SFP, "Non-current assets", "debit"),
    ("investment_property", "Investment property", SFP, "Non-current assets", "debit"),
    ("goodwill", "Goodwill", SFP, "Non-current assets", "debit"),
    ("intangible_assets", "Intangible assets", SFP, "Non-current assets", "debit"),
    ("investments_associates", "Investments in associates and joint ventures", SFP, "Non-current assets", "debit"),
    ("financial_assets_nc", "Other financial assets (non-current)", SFP, "Non-current assets", "debit"),
    ("deferred_tax_assets", "Deferred tax assets", SFP, "Non-current assets", "debit"),
    ("other_nc_assets", "Other non-current assets", SFP, "Non-current assets", "debit"),
    ("inventories", "Inventories", SFP, "Current assets", "debit"),
    ("trade_receivables", "Trade and other receivables", SFP, "Current assets", "debit"),
    ("contract_assets", "Contract assets", SFP, "Current assets", "debit"),
    ("current_tax_assets", "Current tax assets", SFP, "Current assets", "debit"),
    ("financial_assets_c", "Other financial assets (current)", SFP, "Current assets", "debit"),
    ("prepayments", "Prepayments", SFP, "Current assets", "debit"),
    ("cash", "Cash and cash equivalents", SFP, "Current assets", "debit"),
    ("share_capital", "Share capital", SFP, "Equity", "credit"),
    ("share_premium", "Share premium", SFP, "Equity", "credit"),
    ("other_reserves", "Other reserves", SFP, "Equity", "either"),
    ("retained_earnings", "Retained earnings", SFP, "Equity", "either"),
    ("nci", "Non-controlling interests", SFP, "Equity", "credit"),
    ("borrowings_nc", "Borrowings (non-current)", SFP, "Non-current liabilities", "credit"),
    ("lease_liabilities_nc", "Lease liabilities (non-current)", SFP, "Non-current liabilities", "credit"),
    ("deferred_tax_liabilities", "Deferred tax liabilities", SFP, "Non-current liabilities", "credit"),
    ("provisions_nc", "Provisions (non-current)", SFP, "Non-current liabilities", "credit"),
    ("employee_benefits_nc", "Employee benefit obligations", SFP, "Non-current liabilities", "credit"),
    ("other_nc_liabilities", "Other non-current liabilities", SFP, "Non-current liabilities", "credit"),
    ("trade_payables", "Trade and other payables", SFP, "Current liabilities", "credit"),
    ("accruals", "Accruals", SFP, "Current liabilities", "credit"),
    ("contract_liabilities", "Contract liabilities", SFP, "Current liabilities", "credit"),
    ("borrowings_c", "Borrowings (current)", SFP, "Current liabilities", "credit"),
    ("lease_liabilities_c", "Lease liabilities (current)", SFP, "Current liabilities", "credit"),
    ("current_tax_liabilities", "Current tax liabilities", SFP, "Current liabilities", "credit"),
    ("provisions_c", "Provisions (current)", SFP, "Current liabilities", "credit"),
    ("revenue", "Revenue", PL, "Gross profit", "credit"),
    ("cost_of_sales", "Cost of sales", PL, "Gross profit", "debit"),
    ("other_income", "Other income", PL, "Operating profit", "credit"),
    ("distribution_costs", "Distribution costs", PL, "Operating profit", "debit"),
    ("administrative_expenses", "Administrative expenses", PL, "Operating profit", "debit"),
    ("impairment_financial_assets", "Impairment losses on financial assets", PL, "Operating profit", "either"),
    ("other_expenses", "Other expenses", PL, "Operating profit", "debit"),
    ("finance_income", "Finance income", PL, "Profit before tax", "credit"),
    ("finance_costs", "Finance costs", PL, "Profit before tax", "debit"),
    ("share_of_associates", "Share of profit of associates and joint ventures", PL, "Profit before tax", "either"),
    ("income_tax", "Income tax expense", PL, "Profit for the year", "either"),
]
TAXONOMY: Dict[str, Dict[str, Any]] = {
    k: {"key": k, "label": lb, "statement": st, "section": sec, "normal": n, "order": i}
    for i, (k, lb, st, sec, n) in enumerate(_T)
}
BY_LABEL = {v["label"].lower(): k for k, v in TAXONOMY.items()}

SFP_SECTIONS = ["Non-current assets", "Current assets", "Equity", "Non-current liabilities", "Current liabilities"]
PL_STEPS = ["Gross profit", "Operating profit", "Profit before tax", "Profit for the year"]

# Suggestion rules: (regex on the normalised account name, line item, weight,
# reason). Weight 3 = specific wording, 2 = usual wording, 1 = generic.
# Order matters only to break ties; the highest weight wins.
_R: List[Tuple[str, str, int, str]] = [
    (r"right of use|rou asset", "right_of_use_assets", 3, "right-of-use asset"),
    (r"lease liabilit", "lease_liabilities_nc", 2, "lease liability"),
    (r"investment propert", "investment_property", 3, "investment property"),
    (r"goodwill", "goodwill", 3, "goodwill"),
    (r"intangible|software|patent|trademark|licen[cs]e|development cost", "intangible_assets", 2, "intangible asset wording"),
    (r"property plant|plant and machinery|\bppe\b|motor vehicle|furniture|fixtures|computer equipment|office equipment|land and building|\bbuildings?\b|leasehold improvement|machinery", "ppe", 2, "fixed asset wording"),
    (r"accumulated depreciation|acc dep|provision for depreciation", "ppe", 3, "accumulated depreciation nets against PPE"),
    (r"accumulated amortisation|accumulated amortization", "intangible_assets", 3, "accumulated amortisation nets against intangibles"),
    (r"associate|joint venture", "investments_associates", 2, "associate / joint venture"),
    (r"deferred tax asset", "deferred_tax_assets", 3, "deferred tax asset"),
    (r"deferred tax liabilit|deferred taxation", "deferred_tax_liabilities", 3, "deferred tax liability"),
    (r"\binventor|\bstocks?\b|raw material|work in progress|\bwip\b|finished goods", "inventories", 3, "inventory wording"),
    (r"trade receivable|trade debtor|accounts receivable", "trade_receivables", 3, "trade receivable"),
    (r"\bdebtors?\b|receivable", "trade_receivables", 2, "receivable wording"),
    (r"allowance for (doubtful|expected|credit)|provision for (bad|doubtful)|expected credit loss allowance|\becl allowance", "trade_receivables", 3, "loss allowance nets against receivables"),
    (r"contract asset|accrued income|unbilled", "contract_assets", 3, "contract asset / accrued income"),
    (r"prepayment|prepaid", "prepayments", 3, "prepayment"),
    (r"cash at bank|cash in hand|petty cash|cash and cash equivalent|bank balance", "cash", 3, "cash or bank"),
    (r"\bcash\b|\bbank\b|cash equivalent|call deposit|current account", "cash", 2, "cash or bank"),
    (r"overdraft", "borrowings_c", 3, "bank overdraft is a current borrowing"),
    (r"withholding tax receivable|tax recoverable|income tax receivable|current tax asset", "current_tax_assets", 3, "tax recoverable"),
    (r"share capital|ordinary shares|issued capital|called up", "share_capital", 3, "share capital"),
    (r"share premium", "share_premium", 3, "share premium"),
    (r"revaluation reserve|translation reserve|hedging reserve|fair value reserve|capital reserve|other reserve|statutory reserve", "other_reserves", 3, "reserve"),
    (r"retained (earnings|profit)|accumulated (profit|loss)|revenue reserve|profit and loss reserve", "retained_earnings", 3, "retained earnings"),
    (r"non controlling interest|minority interest", "nci", 3, "non-controlling interest"),
    (r"\bloans?\b|borrowing|debenture|bonds? payable|notes payable|term loan", "borrowings_nc", 3, "borrowing"),
    (r"provision", "provisions_c", 1, "provision"),
    (r"warranty provision|restoration|decommission|dilapidation|legal provision|restructuring provision", "provisions_nc", 2, "long-dated provision wording"),
    (r"gratuity|pension|defined benefit|retirement benefit|employee benefit obligation", "employee_benefits_nc", 3, "employee benefit obligation"),
    (r"trade payable|trade creditor|accounts payable", "trade_payables", 3, "trade payable"),
    (r"\bcreditors?\b|payable", "trade_payables", 2, "payable wording"),
    (r"accrual|accrued expense|accrued liabilit", "accruals", 3, "accrual"),
    (r"contract liabilit|deferred revenue|deferred income|customer deposit|advance from customer|unearned revenue", "contract_liabilities", 3, "contract liability / deferred revenue"),
    (r"income tax payable|current tax liabilit|corporation tax payable|company income tax payable|\bcit payable", "current_tax_liabilities", 3, "current tax payable"),
    (r"vat payable|vat output|paye|pension payable|withholding tax payable|wht payable|sales tax payable", "trade_payables", 3, "tax and payroll payables sit in other payables"),
    (r"revenue|\bsales\b|turnover|service income|fee income|contract income", "revenue", 2, "revenue wording"),
    (r"sales return|discount allowed|rebates?|returns and discounts", "revenue", 3, "deduction from revenue (nets against revenue)"),
    (r"factory|production overhead|manufacturing|plant overhead|production cost|conversion cost|freight inwards", "cost_of_sales", 2,
     "production cost wording"),
    (r"cost of (sales|goods sold|revenue)|\bcogs\b|direct (labour|labor|material|cost)|purchases|freight in|carriage inwards", "cost_of_sales", 3, "cost of sales wording"),
    (r"other income|gain on disposal|sundry income|rental income|miscellaneous income|grant income", "other_income", 2, "other income"),
    (r"interest income|investment income|dividend (income|received)|finance income", "finance_income", 3, "finance income"),
    (r"interest expense|finance cost|bank charges|bank interest|loan interest|interest on lease|unwinding", "finance_costs", 3, "finance cost"),
    (r"impairment of (receivable|trade|financial)|bad debt|doubtful debt|expected credit loss|\becl\b", "impairment_financial_assets", 3, "credit loss expense (IAS 1.82(ba))"),
    (r"share of (profit|loss|results) of associate", "share_of_associates", 3, "share of associates"),
    (r"income tax expense|tax expense|taxation charge|current tax expense|deferred tax expense|education tax|company income tax(?! payable)", "income_tax", 3, "tax charge"),
    (r"advertis|marketing|selling|distribution|delivery|carriage outwards|commission paid|sales commission", "distribution_costs", 2, "selling and distribution wording"),
    (r"salar|wages|staff cost|rent|rates|utilit|electric|power|insurance|audit fee|professional fee|legal fee|consult|travel|telephone|internet|printing|stationery|depreciation|amortisation|amortization|repairs|maintenance|office|security|training|subscription|admin", "administrative_expenses", 2, "overhead wording"),
    (r"expense|cost|charges?", "other_expenses", 1, "generic expense wording"),
    (r"exchange (loss|difference)|fx loss|foreign exchange loss|loss on disposal|donation|penalt|fines", "other_expenses", 2, "other expense"),
    (r"exchange gain|fx gain|foreign exchange gain", "other_income", 2, "exchange gain"),
    (r"\bassets?\b", "other_nc_assets", 1, "generic asset wording"),
    (r"liabilit", "other_nc_liabilities", 1, "generic liability wording"),
]
_RULES = [(re.compile(p), k, w, why) for p, k, w, why in _R]
_CURRENT = re.compile(r"\bcurrent\b|short term|within (one|1) year|due in 12|\bst\b")
_NONCURRENT = re.compile(r"non current|long term|after (one|1) year|\blt\b")
_CNC_PAIRS = {"borrowings": ("borrowings_c", "borrowings_nc"), "lease": ("lease_liabilities_c", "lease_liabilities_nc"),
              "provisions": ("provisions_c", "provisions_nc"), "fin": ("financial_assets_c", "financial_assets_nc")}


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())).strip()


def resolve_line_item(value: Any) -> Optional[str]:
    """A line item key from its key or its label (case-insensitive)."""
    if value in (None, ""):
        return None
    v = str(value).strip()
    if v in TAXONOMY:
        return v
    return BY_LABEL.get(v.lower())


def suggest(name: Any, balance: Optional[float] = None) -> Dict[str, Any]:
    """Suggest a line item for one account from its name (and the side of
    its balance). Returns {line_item, label, confidence, reason,
    alternatives}; line_item is None when no rule matches."""
    text = _norm(name)
    # Highest weight wins; between equal weights the longest matched wording
    # (the most specific) wins: "impairment of trade receivables" is an
    # expense, not a receivable.
    hits: Dict[str, Tuple[int, int, str]] = {}
    for rx, key, weight, why in _RULES:
        m = rx.search(text)
        if m and (key not in hits or (weight, len(m.group(0))) > hits[key][:2]):
            hits[key] = (weight, len(m.group(0)), f"'{m.group(0)}': {why}")
    if not hits:
        return {"line_item": None, "label": "", "confidence": "none",
                "reason": "No rule matches the account name; map it by hand", "alternatives": []}
    order = sorted(hits.items(), key=lambda kv: (-kv[1][0], -kv[1][1], TAXONOMY[kv[0]]["order"]))
    key, (weight, _, reason) = order[0]
    notes = []
    # Current / non-current from the wording, where the line item has both.
    for c_key, nc_key in _CNC_PAIRS.values():
        if key in (c_key, nc_key):
            if _CURRENT.search(text) and not _NONCURRENT.search(text):
                key = c_key
            elif _NONCURRENT.search(text):
                key = nc_key
            elif key != "borrowings_c" or "overdraft" not in text:
                notes.append("no current/non-current wording: check the maturity")
                weight = min(weight, 2)
    conf = {3: "high", 2: "medium"}.get(weight, "low")
    normal = TAXONOMY[key]["normal"]
    if balance not in (None, 0) and normal != "either" and "nets against" not in reason:
        side = "debit" if float(balance) > 0 else "credit"
        if side != normal:
            notes.append(f"{side} balance on a {normal}-balance line")
            conf = "low" if conf != "high" else "medium"
    if notes:
        reason += "; " + "; ".join(notes)
    return {"line_item": key, "label": TAXONOMY[key]["label"], "confidence": conf, "reason": reason,
            "alternatives": [TAXONOMY[k]["label"] for k, _ in order[1:3]]}


def suggest_mapping(df: pl.DataFrame, account_column: str, name_column: Optional[str],
                    balance_column: Optional[str] = None, approved: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """One row per account: the approved line item if there is one, else
    the suggestion. Accounts already approved keep their mapping."""
    approved = {str(k): v for k, v in (approved or {}).items()}
    cols = [account_column] + ([name_column] if name_column and name_column != account_column else [])
    agg = [pl.col(balance_column).cast(pl.Float64, strict=False).sum().alias("_bal")] if balance_column else []
    g = df.group_by(cols, maintain_order=True).agg(agg) if agg else df.select(cols).unique(maintain_order=True)
    out = []
    for row in g.iter_rows(named=True):
        acct = str(row[account_column])
        name = row.get(name_column, acct) if name_column else acct
        bal = row.get("_bal")
        if acct in approved and resolve_line_item(approved[acct]):
            k = resolve_line_item(approved[acct])
            out.append({"account": acct, "name": str(name), "line_item": TAXONOMY[k]["label"],
                        "confidence": "approved", "reason": "approved earlier", "balance": bal})
            continue
        s = suggest(name, bal)
        out.append({"account": acct, "name": str(name), "line_item": s["label"], "confidence": s["confidence"],
                    "reason": s["reason"], "balance": bal})
    return out


# ------------------------------------------------------------------ mapping op
def map_accounts(df: pl.DataFrame, account_column: str, balance_column: str, mapping: Dict[str, str],
                 name_column: Optional[str] = None, tolerance: float = 0.0,
                 metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Apply the approved account -> line item mapping to a trial balance.

    Columns added: ifrs_line_key, ifrs_line_item, ifrs_statement,
    ifrs_section, ifrs_mapping_status (approved / unmapped),
    ifrs_suggestion and ifrs_suggestion_reason (for unmapped accounts, to
    help the reviewer), ifrs_mapping_issue_flag and ifrs_mapping_issue.
    """
    for c, what in ((account_column, "account"), (balance_column, "balance")):
        if not c or c not in df.columns:
            raise ValueError(f"IFRS mapping: the {what} column {c!r} isn't in the data")
    if name_column and name_column not in df.columns:
        raise ValueError(f"IFRS mapping: the account name column {name_column!r} isn't in the data")
    clean: Dict[str, str] = {}
    bad = []
    for acct, item in (mapping or {}).items():
        k = resolve_line_item(item)
        if k:
            clean[str(acct)] = k
        elif item not in (None, ""):
            bad.append(f"{acct} -> {item}")
    if bad:
        raise ValueError("IFRS mapping: not IFRS line items: " + "; ".join(bad[:10]))

    accts = df[account_column].cast(pl.Utf8).to_list()
    names = df[name_column].to_list() if name_column else accts
    bals = df[balance_column].cast(pl.Float64, strict=False).to_list()
    # Sides are checked on each line item's net, not per account, so contra
    # accounts (accumulated depreciation, loss allowances) don't flag while
    # a line that nets to the wrong side - receivables in credit - does.
    line_net: Dict[str, float] = {}
    for a, b in zip(accts, bals):
        k = clean.get(str(a))
        if k:
            line_net[k] = line_net.get(k, 0.0) + (b or 0.0)
    wrong_side = {k: v for k, v in line_net.items() if TAXONOMY[k]["normal"] != "either" and abs(v) > tolerance
                  and ("debit" if v > 0 else "credit") != TAXONOMY[k]["normal"]}
    keys, status, sug, why, flag, issue = [], [], [], [], [], []
    for a, n, b in zip(accts, names, bals):
        k = clean.get(str(a))
        problems = []
        if k:
            keys.append(k); status.append("approved"); sug.append(None); why.append(None)
            if k in wrong_side:
                v = wrong_side[k]
                problems.append(f"{TAXONOMY[k]['label']} nets to a {'debit' if v > 0 else 'credit'} of {abs(v):,.2f} "
                                f"(a {TAXONOMY[k]['normal']}-balance line): reclassify or explain")
        else:
            s = suggest(n, b)
            keys.append(None); status.append("unmapped"); sug.append(s["label"] or None); why.append(s["reason"])
            problems.append("not mapped to an IFRS line item")
        flag.append(bool(problems)); issue.append("; ".join(problems) or None)

    out = df.with_columns(
        pl.Series("ifrs_line_key", keys, dtype=pl.Utf8),
        pl.Series("ifrs_line_item", [TAXONOMY[k]["label"] if k else None for k in keys], dtype=pl.Utf8),
        pl.Series("ifrs_statement", [TAXONOMY[k]["statement"] if k else None for k in keys], dtype=pl.Utf8),
        pl.Series("ifrs_section", [TAXONOMY[k]["section"] if k else None for k in keys], dtype=pl.Utf8),
        pl.Series("ifrs_mapping_status", status, dtype=pl.Utf8),
        pl.Series("ifrs_suggestion", sug, dtype=pl.Utf8),
        pl.Series("ifrs_suggestion_reason", why, dtype=pl.Utf8),
        pl.Series("ifrs_mapping_issue_flag", flag, dtype=pl.Boolean),
        pl.Series("ifrs_mapping_issue", issue, dtype=pl.Utf8),
    )
    if metrics_sink is not None:
        n_un = status.count("unmapped")
        unmapped_amt = sum(abs(b or 0) for b, s in zip(bals, status) if s == "unmapped")
        n_side = len(wrong_side)
        stale = sorted(set(clean) - set(map(str, accts)))
        net = sum(b or 0 for b in bals)
        metrics_sink["ifrs_mapping"] = {"accounts": len(accts), "approved": len(accts) - n_un, "unmapped": n_un,
                                        "unmapped_amount": round(unmapped_amt, 2), "wrong_side": [TAXONOMY[k]["label"] for k in wrong_side],
                                        "mapped_accounts_not_in_tb": stale[:50]}
        metrics_sink["checks"] = [
            {"name": "Every account mapped to an IFRS line item", "passed": n_un == 0,
             "detail": f"{n_un} account(s) unmapped, total {unmapped_amt:,.2f}"},
            {"name": "Each line item nets to the side it should", "passed": n_side == 0,
             "detail": (", ".join(TAXONOMY[k]["label"] for k in wrong_side) + ": reclassify or explain") if n_side
                       else "all line items on their expected side"},
            {"name": "Trial balance nets to zero", "passed": bool(abs(net) <= max(tolerance, 0.5)),
             "detail": f"net {net:,.2f}"},
        ]
    return out


# ------------------------------------------------------------- statements op
def build_statements(df: pl.DataFrame, balance_column: str, prior_balance_column: Optional[str] = None,
                     line_column: str = "ifrs_line_key", tolerance: float = 0.5,
                     metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Statement of financial position and statement of profit or loss from
    a mapped trial balance (the output of IFRS account mapping).

    Returns rows: statement, section, line, current_year, prior_year,
    row_type (line / subtotal / total), line_key."""
    if line_column not in df.columns:
        raise ValueError("Financial statements: map the accounts first (IFRS account mapping), "
                         f"no {line_column!r} column")
    for c in [balance_column] + ([prior_balance_column] if prior_balance_column else []):
        if c not in df.columns:
            raise ValueError(f"Financial statements: column {c!r} isn't in the data")
    vals = [pl.col(balance_column).cast(pl.Float64, strict=False).fill_null(0).sum().alias("cy")]
    if prior_balance_column:
        vals.append(pl.col(prior_balance_column).cast(pl.Float64, strict=False).fill_null(0).sum().alias("py"))
    sums = df.group_by(line_column, maintain_order=True).agg(vals)
    tb: Dict[Optional[str], Tuple[float, float]] = {
        r[line_column]: (r["cy"], r.get("py", 0.0) if prior_balance_column else 0.0)
        for r in sums.iter_rows(named=True)}
    unmapped = tb.pop(None, (0.0, 0.0))

    def present(k: str) -> Tuple[float, float]:
        cy, py = tb.get(k, (0.0, 0.0))
        sign = 1 if TAXONOMY[k]["statement"] == SFP and TAXONOMY[k]["section"].endswith("assets") else -1
        return sign * cy, sign * py

    rows: List[Dict[str, Any]] = []

    def add(statement, section, line, cy, py, kind, key=None):
        rows.append({"statement": statement, "section": section, "line": line, "current_year": round(cy, 2),
                     "prior_year": round(py, 2) if prior_balance_column else None, "row_type": kind, "line_key": key})

    # Profit or loss
    running = [0.0, 0.0]
    for step in PL_STEPS:
        for k, t in TAXONOMY.items():
            if t["statement"] == PL and t["section"] == step and k in tb:
                cy, py = present(k)
                running[0] += cy; running[1] += py
                add(PL, step, t["label"], cy, py, "line", k)
        add(PL, step, step, running[0], running[1], "total" if step == PL_STEPS[-1] else "subtotal")
    profit = tuple(running)

    # Financial position
    totals: Dict[str, Tuple[float, float]] = {}
    for sec in SFP_SECTIONS:
        s = [0.0, 0.0]
        for k, t in TAXONOMY.items():
            if t["statement"] == SFP and t["section"] == sec and k in tb:
                cy, py = present(k)
                s[0] += cy; s[1] += py
                add(SFP, sec, t["label"], cy, py, "line", k)
        if sec == "Equity":
            # The year's result sits in equity until the books are closed.
            add(SFP, sec, "Profit for the year (not yet closed to retained earnings)", profit[0], profit[1], "line")
            s[0] += profit[0]; s[1] += profit[1]
        totals[sec] = (s[0], s[1])
        add(SFP, sec, f"Total {sec[0].lower() + sec[1:]}", s[0], s[1], "subtotal")
        if sec == "Current assets":
            ta = tuple(totals["Non-current assets"][i] + totals["Current assets"][i] for i in (0, 1))
            add(SFP, "Assets", "Total assets", ta[0], ta[1], "total")
    tl = tuple(totals["Non-current liabilities"][i] + totals["Current liabilities"][i] for i in (0, 1))
    add(SFP, "Liabilities", "Total liabilities", tl[0], tl[1], "subtotal")
    tel = tuple(totals["Equity"][i] + tl[i] for i in (0, 1))
    add(SFP, "Equity and liabilities", "Total equity and liabilities", tel[0], tel[1], "total")
    ta = tuple(totals["Non-current assets"][i] + totals["Current assets"][i] for i in (0, 1))

    out = pl.DataFrame(rows, schema={"statement": pl.Utf8, "section": pl.Utf8, "line": pl.Utf8,
                                     "current_year": pl.Float64, "prior_year": pl.Float64,
                                     "row_type": pl.Utf8, "line_key": pl.Utf8})
    if not prior_balance_column:
        out = out.drop("prior_year")
    if metrics_sink is not None:
        diff = (ta[0] - tel[0], ta[1] - tel[1])
        checks = [{"name": "Statement of financial position balances (current year)",
                   "passed": bool(abs(diff[0]) <= tolerance),
                   "detail": f"assets {ta[0]:,.2f} vs equity and liabilities {tel[0]:,.2f}"},
                  {"name": "No unmapped balances left out",
                   "passed": bool(abs(unmapped[0]) <= tolerance and abs(unmapped[1]) <= tolerance),
                   "detail": f"unmapped net {unmapped[0]:,.2f}"}]
        if prior_balance_column:
            checks.insert(1, {"name": "Statement of financial position balances (prior year)",
                              "passed": bool(abs(diff[1]) <= tolerance),
                              "detail": f"assets {ta[1]:,.2f} vs equity and liabilities {tel[1]:,.2f}"})
        metrics_sink["checks"] = checks
        metrics_sink["statements"] = {"total_assets": round(ta[0], 2), "total_equity_and_liabilities": round(tel[0], 2),
                                      "profit_for_the_year": round(profit[0], 2), "unmapped_net": round(unmapped[0], 2)}
    return out


# ------------------------------------------------------------- consolidation
def consolidate(df: pl.DataFrame, entity_column: str, account_column: str, balance_column: str,
                name_column: Optional[str] = None, eliminations: Optional[List[Dict[str, Any]]] = None,
                intercompany_accounts: Optional[List[str]] = None, tolerance: float = 0.5,
                metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Add entity trial balances and apply elimination entries.

    eliminations: [{"description", "account", "amount"}], amount
    debit-positive; each entry's lines must net to zero overall.
    intercompany_accounts: accounts that must be nil after eliminations.

    Returns one row per account: account, name, a column per entity,
    eliminations, consolidated, intercompany (bool), consolidation_issue."""
    for c, what in ((entity_column, "entity"), (account_column, "account"), (balance_column, "balance")):
        if not c or c not in df.columns:
            raise ValueError(f"Consolidation: the {what} column {c!r} isn't in the data")
    work = df.with_columns(pl.col(entity_column).cast(pl.Utf8).alias("_e"), pl.col(account_column).cast(pl.Utf8).alias("_a"),
                           pl.col(balance_column).cast(pl.Float64, strict=False).fill_null(0).alias("_b"))
    if len({entity_column, account_column, balance_column}) < 3:
        raise ValueError("Consolidation: the entity, account and balance columns must be three different columns")
    if name_column in (entity_column, account_column, balance_column):
        name_column = None
    entities = work["_e"].unique(maintain_order=True).to_list()
    if len(entities) < 2:
        raise ValueError(f"Consolidation: found {len(entities)} entity in {entity_column!r}; a group needs two or more")
    if len(entities) > 100:
        raise ValueError(f"Consolidation: {entity_column!r} has {len(entities):,} different values; "
                         "is it the entity column? (100 entities at most)")
    wide = work.pivot(on="_e", index="_a", values="_b", aggregate_function="sum", sort_columns=False).fill_null(0)
    names = None
    if name_column and name_column in df.columns:
        names = work.group_by("_a", maintain_order=True).agg(pl.col(name_column).cast(pl.Utf8).first().alias("name"))

    elim: Dict[str, float] = {}
    bad_lines = []
    for e in eliminations or []:
        a = str(e.get("account") or "").strip()
        if not a:
            continue
        try:
            amt = float(str(e.get("amount")).replace(",", ""))
        except (TypeError, ValueError):
            bad_lines.append(f"{e.get('description') or a}: amount {e.get('amount')!r} isn't a number")
            continue
        elim[a] = elim.get(a, 0.0) + amt
    if bad_lines:
        raise ValueError("Consolidation: " + "; ".join(bad_lines))
    known = set(wide["_a"].to_list())
    new_accts = [a for a in elim if a not in known]
    if new_accts:
        wide = pl.concat([wide, pl.DataFrame({"_a": new_accts, **{e: [0.0] * len(new_accts) for e in entities}})],
                         how="diagonal_relaxed")
    ic = {str(a).strip() for a in (intercompany_accounts or []) if str(a).strip()}
    out = wide.with_columns(
        pl.col("_a").replace_strict(elim, default=0.0, return_dtype=pl.Float64).alias("eliminations"))
    out = out.with_columns((pl.sum_horizontal([pl.col(e) for e in entities]) + pl.col("eliminations")).round(2)
                           .alias("consolidated"),
                           pl.col("_a").is_in(list(ic)).alias("intercompany"))
    out = out.with_columns(
        pl.when(pl.col("intercompany") & (pl.col("consolidated").abs() > tolerance))
        .then(pl.lit("intercompany balance not eliminated")).otherwise(None).alias("consolidation_issue"))
    out = out.rename({"_a": account_column})
    if names is not None:
        out = out.join(names.rename({"_a": account_column}), on=account_column, how="left").rename({"name": name_column})
        out = out.select([account_column, name_column] + [c for c in out.columns if c not in (account_column, name_column)])

    if metrics_sink is not None:
        per_entity = {e: round(float(work.filter(pl.col("_e") == e)["_b"].sum()), 2) for e in entities}
        elim_net = round(sum(elim.values()), 2)
        ic_left = out.filter(pl.col("consolidation_issue").is_not_null()).height
        metrics_sink["consolidation"] = {"entities": entities, "entity_nets": per_entity,
                                         "elimination_net": elim_net, "new_accounts_from_eliminations": new_accts}
        metrics_sink["checks"] = [
            {"name": "Each entity's trial balance nets to zero", "passed": all(abs(v) <= tolerance for v in per_entity.values()),
             "detail": ", ".join(f"{e}: {v:,.2f}" for e, v in per_entity.items())},
            {"name": "Elimination entries net to zero", "passed": bool(abs(elim_net) <= tolerance),
             "detail": f"net {elim_net:,.2f}"},
            {"name": "Intercompany accounts cleared", "passed": ic_left == 0 if ic else True,
             "detail": f"{ic_left} intercompany account(s) left after eliminations" if ic
                       else "no intercompany accounts listed"},
        ]
    return out


# ----------------------------------------------------- disclosure agreement
def agree_disclosures(df: pl.DataFrame, disclosed: List[Dict[str, Any]], tolerance: float = 0.5,
                      metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Agree figures from the notes or draft accounts to the built
    statements (the output of Financial statements).

    disclosed: [{"line": line item or subtotal name as in the statements,
    "period": "CY" or "PY", "amount": as disclosed}]. Adds disclosed_cy,
    disclosed_py, disclosure_difference_cy/_py and disclosure_flag."""
    if "line" not in df.columns or "current_year" not in df.columns:
        raise ValueError("Disclosure agreement runs on built statements: run IFRS financial statements first and agree to its output")
    want: Dict[Tuple[str, str], float] = {}
    for d in disclosed or []:
        line = str(d.get("line") or "").strip()
        if not line:
            continue
        per = str(d.get("period") or "CY").strip().upper()
        if per not in ("CY", "PY"):
            raise ValueError(f"Disclosure agreement: period must be CY or PY, got {per!r} for {line!r}")
        try:
            want[(line.lower(), per)] = float(str(d.get("amount")).replace(",", "").replace("(", "-").replace(")", ""))
        except (TypeError, ValueError):
            raise ValueError(f"Disclosure agreement: amount for {line!r} isn't a number: {d.get('amount')!r}")
    if not want:
        raise ValueError("Disclosure agreement: list at least one disclosed figure")
    lines = [str(x).lower() for x in df["line"].to_list()]
    missing = sorted({ln for ln, _ in want} - set(lines))
    has_py = "prior_year" in df.columns
    if any(p == "PY" for _, p in want) and not has_py:
        raise ValueError("Disclosure agreement: the statements have no prior year column")
    dcy = [want.get((ln, "CY")) for ln in lines]
    dpy = [want.get((ln, "PY")) for ln in lines]
    out = df.with_columns(pl.Series("disclosed_cy", dcy, dtype=pl.Float64), pl.Series("disclosed_py", dpy, dtype=pl.Float64))
    out = out.with_columns((pl.col("disclosed_cy") - pl.col("current_year")).round(2).alias("disclosure_difference_cy"),
                           ((pl.col("disclosed_py") - pl.col("prior_year")) if has_py else pl.lit(None, pl.Float64))
                           .round(2).alias("disclosure_difference_py"))
    out = out.with_columns(((pl.col("disclosure_difference_cy").abs() > tolerance).fill_null(False)
                            | (pl.col("disclosure_difference_py").abs() > tolerance).fill_null(False)).alias("disclosure_flag"))
    if metrics_sink is not None:
        n_bad = int(out["disclosure_flag"].sum())
        metrics_sink["checks"] = [
            {"name": "Disclosed figures agree to the statements", "passed": n_bad == 0,
             "detail": f"{n_bad} line(s) differ by more than {tolerance:,.2f}"},
            {"name": "Every disclosed line found in the statements", "passed": not missing,
             "detail": ("not found: " + ", ".join(missing[:10])) if missing else f"all {len(want)} disclosed figure(s) found"},
        ]
    return out
