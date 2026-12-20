"""Form specs for the operations that the registry marks
requires_specific_dialog (IFRS/IAS, SOX, COSO). Their parameters are
structured (column-role mappings, threshold maps, conflict tables), so the
generic schema can't describe them well; these specs mirror the PySide
dialogs (gui/dialogs/*_dialog.py) field for field.

kind "roles":   {role: column} mapping, each role a column picker
kind "numbermap": {key: number} map with labelled fields
"""

def R(key, label, kind="num", required=True, help=""):
    return {"key": key, "label": label, "type": kind, "required": required, "help": help}


SPECS = {
    "ifrs_map_accounts": {
        "intro": "Map each account to an IFRS line item. Suggest fills the table from fixed keyword rules on the account names, "
                 "with the reason and confidence for each; check and change any line, then apply. Only the mapping you apply is used.",
        "fields": {"mapping": {"kind": "ifrsmap", "required": True, "label": "Account mapping",
                               "help": "Low-confidence and wrong-side suggestions need a closer look. Accounts left blank stay unmapped and are reported."}}},
    "ifrs_consolidate": {
        "intro": "Adds the entities' trial balances, applies your elimination entries and checks them.",
        "fields": {"eliminations": {"kind": "table", "required": False, "label": "Elimination entries",
                                    "help": "Debit positive, credit negative; the entries must net to zero",
                                    "columns": [{"k": "description", "kind": "text", "w": 0.4, "ph": "Description"},
                                                {"k": "account", "kind": "text", "w": 0.3, "ph": "Account"},
                                                {"k": "amount", "kind": "text", "type": "number", "w": 0.3, "ph": "Amount (Dr +)"}],
                                    "blank": {"description": "", "account": "", "amount": ""}, "default": []},
                   "intercompany_accounts": {"kind": "tags", "required": False, "label": "Intercompany accounts",
                                             "help": "Comma-separated account codes that must be nil after eliminations"}}},
    "ifrs_disclosure_agreement": {
        "intro": "Type the figures as they appear in the notes or draft accounts; each is agreed to the statements built from the trial balance.",
        "fields": {"disclosed": {"kind": "table", "required": True, "label": "Disclosed figures",
                                 "help": "Line or subtotal as named in the statements, e.g. Revenue, Total assets",
                                 "columns": [{"k": "line", "kind": "text", "w": 0.5, "ph": "Line"},
                                             {"k": "period", "kind": "select", "w": 0.2, "options": ["CY", "PY"]},
                                             {"k": "amount", "kind": "text", "type": "number", "w": 0.3, "ph": "Amount"}],
                                 "blank": {"line": "", "period": "CY", "amount": ""}, "default": []}}},
    "ifrs9_provision_matrix": {
        "intro": "Lifetime expected credit losses on trade receivables from your historical loss rates by ageing "
                 "bucket (IFRS 9 simplified approach), compared with the allowance management booked.",
        "fields": {
            "mapping": {"kind": "roles", "label": "Column mapping", "roles": [
                R("amount", "Receivable amount"),
                R("dpd", "Days past due", required=False, help="Or map the due date and give the reporting date"),
                R("due_date", "Due date", "date", False)]},
            "buckets": {"kind": "table", "label": "Ageing buckets and loss rates",
                        "help": "Upper limit in days past due (leave blank on the last bucket). Loss rates are the entity's own history.",
                        "columns": [{"k": "label", "kind": "text", "w": 0.4, "ph": "Bucket"},
                                    {"k": "max_days", "kind": "text", "type": "int", "w": 0.3, "ph": "Up to days"},
                                    {"k": "loss_rate_pct", "kind": "text", "type": "number", "w": 0.3, "ph": "Loss rate %"}],
                        "blank": {"label": "", "max_days": "", "loss_rate_pct": ""},
                        "default": [{"label": "Not yet due", "max_days": "0", "loss_rate_pct": ""},
                                    {"label": "1-30 days", "max_days": "30", "loss_rate_pct": ""},
                                    {"label": "31-60 days", "max_days": "60", "loss_rate_pct": ""},
                                    {"label": "61-90 days", "max_days": "90", "loss_rate_pct": ""},
                                    {"label": "Over 90 days", "max_days": "", "loss_rate_pct": ""}],
                        "required": True},
        }},
    "ifrs9_staging": {
        "intro": "Stages each exposure under IFRS 9 from days past due (or due/as-of dates) and, if PDs are mapped, a significant increase in credit risk.",
        "fields": {
            "mapping": {"kind": "roles", "label": "Column mapping", "roles": [
                R("dpd", "Days past due", required=False, help="Or map the as-of and due dates below"),
                R("exposure", "Exposure (EAD)"),
                R("pd", "Probability of default (0–1)", required=False),
                R("lgd", "Loss given default (0–1)", required=False),
                R("payment_date", "Report / as-of date", "date", False),
                R("due_date", "Due date", "date", False),
                R("lifetime_pd", "Lifetime PD (0–1), for stage 2", required=False,
                  help="Or map the remaining term to derive it from the 12-month PD"),
                R("remaining_term_years", "Remaining term (years)", required=False),
                R("pd_current", "Current PD", required=False, help="With PD at origination: SICR test"),
                R("pd_origination", "PD at origination", required=False)]},
            "thresholds": {"kind": "numbermap", "label": "Staging thresholds", "items": [
                {"key": "stage2_threshold", "label": "Stage 2 from (days past due)", "default": 30},
                {"key": "stage3_threshold", "label": "Stage 3 from (days past due)", "default": 90},
                {"key": "sicr_pd_multiplier", "label": "SICR: PD increase multiple", "default": 2.0},
                {"key": "stage3_pd", "label": "Stage 3 (credit-impaired) PD", "default": 1.0}]},
        }},
    "ifrs9_scenario_ecl": {
        "intro": "Probability-weighted expected credit loss across scenarios, optionally compared with management's booked ECL.",
        "fields": {
            "mapping": {"kind": "roles", "label": "Column mapping", "roles": [
                R("exposure", "Exposure (EAD)"), R("lgd", "Loss given default (0–1)"),
                R("pd_base", "Base case PD"), R("pd_upside", "Upside PD", required=False),
                R("pd_downside", "Downside PD", required=False),
                R("management_ecl", "Management's booked ECL", required=False)]},
            "weights": {"kind": "numbermap", "label": "Scenario weights", "items": [
                {"key": "base", "label": "Base", "default": 0.5}, {"key": "upside", "label": "Upside", "default": 0.25},
                {"key": "downside", "label": "Downside", "default": 0.25}]},
        }},
    "sox_control_evaluation": {
        "intro": "One row per control from your risk and control matrix, with its test results. Deficiencies are classed "
                 "from the potential misstatement and likelihood you assessed; the rule used is written beside each control.",
        "fields": {
            "mapping": {"kind": "roles", "label": "Column mapping", "roles": [
                R("control_id", "Control ID", "text"), R("frequency", "Frequency", "text",
                  help="annual, quarterly, monthly, weekly, daily, multiple daily, recurring"),
                R("tested", "Items tested"), R("deviations", "Deviations found"),
                R("design_effective", "Design effective (yes/no)", "text", required=False),
                R("automated", "Automated control (yes/no)", "text", required=False, help="Tested once, with effective ITGCs"),
                R("potential_misstatement", "Potential misstatement", required=False),
                R("likelihood", "Likelihood", "text", required=False, help="remote, reasonably possible or probable"),
                R("compensating_control", "Effective compensating control (yes/no)", "text", required=False),
                R("group", "Account or assertion (for aggregation)", "text", required=False)]},
            "sample_sizes": {"kind": "numbermap", "label": "Required sample by frequency", "required": False, "items": [
                {"key": k, "label": k.capitalize(), "default": v} for k, v in
                (("annual", 1), ("quarterly", 2), ("monthly", 2), ("weekly", 5), ("daily", 20), ("multiple daily", 25), ("recurring", 25))]},
        }},
    "isa505_confirmations": {
        "intro": "One row per confirmation request. Statuses update as replies come in; differences net of reconciling items "
                 "that remain are exceptions.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("party", "Party", "text"), R("book_balance", "Balance per books"),
            R("confirmed_amount", "Confirmed amount", required=False),
            R("sent_date", "Date sent", "date", required=False), R("response_date", "Date of reply", "date", required=False),
            R("reconciling_items", "Reconciling items (explained)", required=False),
            R("alternative_procedures_amount", "Verified by alternative procedures", required=False)]}}},
    "isa550_related_parties": {
        "intro": "List the related parties management gave you (and any you found). Transactions are matched on the identifier, "
                 "or on the name without case, punctuation and suffixes such as Ltd or Plc.",
        "fields": {"parties": {"kind": "table", "required": True, "label": "Related party list",
                               "columns": [{"k": "name", "kind": "text", "w": 0.4, "ph": "Name"},
                                           {"k": "identifier", "kind": "text", "w": 0.3, "ph": "Tax ID / account"},
                                           {"k": "relationship", "kind": "text", "w": 0.3, "ph": "Relationship"}],
                               "blank": {"name": "", "identifier": "", "relationship": ""}, "default": []}}},
    "altman_z_score": {
        "intro": "Altman Z-score as a going-concern indicator (ISA 570). Every input must be mapped; nothing is estimated.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("current_assets", "Current assets"), R("current_liabilities", "Current liabilities"),
            R("total_assets", "Total assets"), R("retained_earnings", "Retained earnings"),
            R("ebit", "EBIT (operating profit)", help="Not EBITDA, not net income"),
            R("total_liabilities", "Total liabilities"), R("revenue", "Revenue"),
            R("total_equity", "Book equity", required=False, help="Private-company model"),
            R("market_value_equity", "Market value of equity", required=False, help="Public-company model")]}}},
    "ifrs16_lease_liability": {
        "intro": "Recomputes each lease liability from payments, remaining periods and the incremental borrowing rate, and flags IBRs outside the benchmark.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("payment", "Periodic payment"), R("periods", "Remaining periods"),
            R("management_ibr", "Management's IBR (e.g. 0.05)"), R("benchmark_ibr", "Benchmark IBR", required=False),
            R("initial_direct_costs", "Initial direct costs", required=False),
            R("lease_incentives", "Lease incentives", required=False),
            R("booked_liability", "Booked lease liability", required=False,
              help="Compared with the recalculation; differences above the tolerance are flagged")]}}},
    "ias2_nrv_writedown": {
        "intro": "Compares carrying cost with net realisable value and computes the write-down IAS 2 requires.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("cost", "Carrying cost"), R("selling_price", "Estimated selling price"),
            R("costs_to_sell", "Estimated costs to sell", required=False),
            R("quantity", "Quantity", required=False, help="Multiplies to a total write-down")]}}},
    "ias21_fx_rate_check": {
        "intro": "Checks booked foreign-exchange rates against a benchmark rate within a tolerance.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("booked_rate", "Booked FX rate"), R("benchmark_rate", "Benchmark FX rate"),
            R("local_amount", "Foreign-currency amount", required=False)]}}},
    "ias37_provision_trend": {
        "intro": "Flags provisions whose year-on-year movement exceeds the threshold.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("prior_year", "Prior-year balance"), R("current_year", "Current-year balance"),
            R("settlement_flag", "Settlement / claim flag", "any", False)]}}},
    "ias12_dta_recoverability": {
        "intro": "Tests whether deferred tax assets are recoverable from the taxable profit they imply.",
        "fields": {"mapping": {"kind": "roles", "label": "Column mapping", "roles": [
            R("dta_balance", "Deferred tax asset balance"), R("tax_rate", "Tax rate"),
            R("utilization_years", "Utilisation years remaining")]}}},
    "coso_risk_heatmap": {
        "intro": "Maps risk categories to the five COSO components and scores them as a heat map.",
        "fields": {"category_column": {"kind": "column", "required": True, "label": "Risk category column"},
                   "risk_score_column": {"kind": "column", "required": True, "label": "Risk score column"},
                   "mapping": {"kind": "mapping", "label": "Category → COSO component",
                               "options": ["Control Environment", "Risk Assessment", "Control Activities",
                                           "Information & Communication", "Monitoring Activities"],
                               "fromValuesOf": "category_column"}}},
    "sox_sod_analysis": {
        "intro": "Finds users who hold conflicting roles (segregation of duties).",
        "fields": {"user_column": {"kind": "column", "required": True, "label": "User column"},
                   "action_column": {"kind": "column", "required": True, "label": "Role / action column"},
                   "conflicts": {"kind": "conflicts", "required": True, "label": "Conflicting role pairs",
                                 "templates": {
                                     "Procure to pay": [["Create Vendor", "Pay Vendor"], ["Create PO", "Approve PO"], ["Receive Goods", "Approve Invoice"]],
                                     "Order to cash": [["Create Customer", "Approve Credit Limit"], ["Create Sales Order", "Edit Price Master"], ["Post Payment", "Issue Credit Memo"]],
                                     "General ledger": [["Create Journal Entry", "Post Journal Entry"], ["Open Period", "Close Period"]]}},
                   "object_column": {"kind": "column", "required": False, "label": "Same object column",
                                     "help": "Vendor, invoice or journal ID: only conflicts on the same object count"},
                   "date_column": {"kind": "column", "required": False, "label": "Date column (for a time window)"},
                   "window_days": {"kind": "float", "required": False, "label": "All within days"},
                   "mitigations": {"kind": "table", "required": False, "label": "Mitigating controls",
                                   "help": "A breach by this user is reported as mitigated, with the control's reference",
                                   "columns": [{"k": "user", "kind": "text", "w": 0.3, "ph": "User"},
                                               {"k": "conflict", "kind": "text", "w": 0.3, "ph": "Conflict (blank = any)"},
                                               {"k": "reference", "kind": "text", "w": 0.4, "ph": "Control reference"}],
                                   "blank": {"user": "", "conflict": "", "reference": ""}, "default": []}}},
    "sox_access_review": {
        "intro": "Flags accounts that are still active for terminated or inactive users.",
        "fields": {"status_column": {"kind": "column", "required": True, "label": "Employment status column"},
                   "terminated_values": {"kind": "tags", "default": "Terminated, Inactive, Disabled, Suspended",
                                         "label": "Status values that mean 'left'"}}},
}


def _all_specs():
    from caatmaster.core.compliance_rule_library import wizard_specs
    return {**wizard_specs(), **SPECS}


def apply_spec(op_id: str, fields: list) -> list:
    spec = _all_specs().get(op_id)
    if not spec:
        return fields
    for f in fields:
        over = spec["fields"].get(f["key"])
        if over:
            f.update({k: v for k, v in over.items() if k not in ("kind",)})
            f["kind"] = over["kind"]
            if "default" in over:
                f["default"] = over["default"]
            if over["kind"] == "ifrsmap":
                from caatmaster.core.ifrs_statements import TAXONOMY
                f["options"] = [""] + [t["label"] for t in TAXONOMY.values()]
                f["lineItems"] = {k: t["label"] for k, t in TAXONOMY.items()}
                f.setdefault("default", [])
            if over["kind"] == "numbermap":
                f["default"] = {i["key"]: i["default"] for i in over["items"]}
    return fields


def coerce_table(columns: list, rows) -> list:
    """Rows from a table field: numbers parsed per column type, fully empty
    rows dropped. A cell that should be a number and isn't is an error."""
    out = []
    for r in rows or []:
        row, empty = {}, True
        for c in columns:
            raw = r.get(c["k"], "")
            raw = "" if raw is None else str(raw).strip()
            if raw != "":
                empty = False
            if c.get("type") in ("number", "int"):
                if raw == "":
                    row[c["k"]] = None
                else:
                    try:
                        num = float(raw.replace(",", ""))
                    except ValueError:
                        raise ValueError(f"'{raw}' is not a number ({c.get('ph') or c['k']})")
                    row[c["k"]] = int(num) if c["type"] == "int" else num
            else:
                row[c["k"]] = raw
        if not empty:
            out.append(row)
    return out


def coerce(kind: str, v):
    if kind == "ifrsmap":
        from caatmaster.core.ifrs_statements import resolve_line_item
        if isinstance(v, dict) and all(isinstance(x, dict) for x in v.values()):
            rows = list(v.values())                 # rows keyed by position
        elif isinstance(v, dict):
            rows = [{"account": k, "line_item": x} for k, x in v.items()]
        else:
            rows = list(v or [])
        out, bad = {}, []
        for r in rows:
            acct, item = str(r.get("account") or "").strip(), str(r.get("line_item") or "").strip()
            if not acct or not item:
                continue
            key = resolve_line_item(item)
            if key:
                out[acct] = key
            else:
                bad.append(f"{acct}: {item}")
        if bad:
            raise ValueError("Not IFRS line items: " + "; ".join(bad[:5]))
        return out
    if kind == "roles":
        return {k: c for k, c in dict(v).items() if c}
    if kind == "numbermap":
        def num_or_text(x):
            t = str(x).strip()
            if t == "":
                return None
            try:
                return float(t.replace(",", ""))
            except ValueError:
                return t                      # a text setting, e.g. the value that marks a manual entry
        return {k: num_or_text(x) for k, x in dict(v).items()}
    if kind == "conflicts":
        out = []
        for r in v:
            roles = [x.strip() for x in (r.get("a", ""), r.get("b", ""), r.get("c", "")) if str(x).strip()]
            if len(roles) >= 2:
                out.append({"roles": roles, "severity": r.get("severity") or "High"})
        return out
    return v


def guess_roles(roles: list, columns: list, kinds: dict) -> dict:
    """Best-effort initial mapping: a column whose name contains the role's
    key or label words, of a compatible type."""
    import re
    out, used = {}, set()
    for r in roles:
        words = [w for w in re.split(r"[^a-z0-9]+", (r["key"] + " " + r["label"]).lower()) if len(w) > 2 and w not in ("the", "column", "optional")]
        best = None
        for c in columns:
            if c in used:
                continue
            lc = c.lower()
            if r["type"] == "num" and kinds.get(c) not in ("num", None):
                continue
            if r["type"] == "date" and kinds.get(c) != "date":
                continue
            if any(w in lc for w in words):
                best = c
                break
        if best:
            out[r["key"]] = best
            used.add(best)
    return out
