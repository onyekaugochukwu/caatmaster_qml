"""Analysis reports and findings as plain data for any front end.

`build(op_id, result, params, metrics)` turns the engine's report builders
(core/report_builders.py) into {title, verdict, summary, tables, notes,
chart}; `findings(frames)` lists every boolean flag column with flagged
rows. Toolkit-free."""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, Iterable, List, Optional, Tuple

import polars as pl


def _fmt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v != v:
            return ""
        return f"{v:,.2f}" if abs(v) >= 1000 else f"{v:.4g}" if abs(v) < 1 else f"{v:,.2f}"
    if isinstance(v, (_dt.datetime,)):
        return v.strftime("%d %b %Y %H:%M")
    if isinstance(v, _dt.date):
        return v.strftime("%d %b %Y")
    return str(v)


GENERAL_REPORT_CATEGORIES = ("audit", "financial")


def has_report(op_id: str) -> bool:
    from caatmaster.core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    return (op_id in AUDIT_REPORT_BUILDERS or op_id in ML_REPORT_BUILDERS_WITH_METRICS
            or OPERATION_REGISTRY.get(op_id, {}).get("category") in GENERAL_REPORT_CATEGORIES
            or op_id.startswith("sample_evaluation_"))


def _metric_title(k: str) -> str:
    return k.replace("_", " ").capitalize()


def general_report(op_id: str, result: pl.DataFrame, params: dict, metrics: Optional[dict],
                   max_rows: int = 50) -> Dict[str, Any]:
    """A report for any audit or financial step: its checks, the figures it
    computed (sample limits, matrix totals, scoping coverage ...) and the
    rows it flagged."""
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    op = OPERATION_REGISTRY.get(op_id, {})
    metrics = metrics or {}
    out = {"title": op.get("display_name", op_id), "summary": [], "notes": [], "tables": [], "chart": None, "verdict": ""}
    checks = metrics.get("checks") or []
    if checks:
        bad = [c for c in checks if not c.get("passed")]
        out["verdict"] = "All checks met" if not bad else f"{len(bad)} of {len(checks)} checks not met"
        out["tables"].append({"name": "Checks", "columns": ["Check", "Result", "Detail"],
                              "rows": [[c.get("name", ""), "met" if c.get("passed") else "NOT met", c.get("detail", "")]
                                       for c in checks], "total": len(checks)})
    for k, v in metrics.items():
        if k == "checks":
            continue
        if isinstance(v, dict):
            flat = {kk: vv for kk, vv in v.items() if not isinstance(vv, (dict, list))}
            nested = {kk: vv for kk, vv in v.items() if isinstance(vv, dict)}
            for kk, vv in flat.items():
                out["summary"].append({"k": _metric_title(kk), "v": _fmt(vv)})
            for kk, vv in nested.items():
                if all(not isinstance(x, (dict, list)) for x in vv.values()):
                    out["tables"].append({"name": _metric_title(kk), "columns": ["Measure", "Value"],
                                          "rows": [[_metric_title(a), _fmt(b)] for a, b in vv.items()], "total": len(vv)})
                elif all(isinstance(x, dict) for x in vv.values()):
                    cols = sorted({c for x in vv.values() for c in x})
                    out["tables"].append({"name": _metric_title(kk), "columns": [""] + [_metric_title(c) for c in cols],
                                          "rows": [[a] + [_fmt(x.get(c)) for c in cols] for a, x in vv.items()], "total": len(vv)})
            for kk, vv in v.items():
                if isinstance(vv, list) and vv and all(isinstance(x, dict) for x in vv):
                    cols = list(dict.fromkeys(c for x in vv for c in x))
                    out["tables"].append({"name": _metric_title(kk), "columns": [_metric_title(c) for c in cols],
                                          "rows": [[_fmt(x.get(c)) for c in cols] for x in vv[:max_rows]], "total": len(vv)})
                elif isinstance(vv, list) and vv:
                    out["notes"].append(f"{_metric_title(kk)}: " + ", ".join(str(x) for x in vv[:20]))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            cols = list(dict.fromkeys(c for x in v for c in x))
            out["tables"].append({"name": _metric_title(k), "columns": [_metric_title(c) for c in cols],
                                  "rows": [[_fmt(x.get(c)) for c in cols] for x in v[:max_rows]], "total": len(v)})
        elif not isinstance(v, (dict, list)):
            out["summary"].append({"k": _metric_title(k), "v": _fmt(v)})
    declared = op.get("creates_columns")
    made = [c for c in (declared if isinstance(declared, list) else []) if c in result.columns]
    for c in made:
        if result.schema[c] == pl.Boolean:
            n = int(result[c].sum() or 0)
            out["summary"].append({"k": finding_label(c) or _metric_title(c), "v": f"{n:,} of {result.height:,} rows"})
    out["summary"].insert(0, {"k": "Rows", "v": f"{result.height:,}"})
    if not checks and not metrics:
        out["notes"].append("This step adds columns to each row; the flagged rows are in Findings.")
    return out


def build(op_id: str, result: pl.DataFrame, params: dict, metrics: Optional[dict] = None,
          max_rows: int = 50) -> Optional[Dict[str, Any]]:
    from caatmaster.core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
    if op_id in AUDIT_REPORT_BUILDERS:
        rep = AUDIT_REPORT_BUILDERS[op_id](result, params)
    elif op_id in ML_REPORT_BUILDERS_WITH_METRICS:
        rep = ML_REPORT_BUILDERS_WITH_METRICS[op_id](result, params, metrics or {})
    elif has_report(op_id):
        return general_report(op_id, result, params, metrics, max_rows)
    else:
        return None
    out = {"title": rep.title, "summary": [{"k": k, "v": v} for k, v in rep.summary], "notes": list(rep.notes),
           "tables": [], "chart": None, "verdict": ""}
    for k, v in rep.summary:
        if "verdict" in k.lower():
            out["verdict"] = v
    for name, df in rep.tables:
        out["tables"].append({"name": name, "columns": list(df.columns),
                              "rows": [[_fmt(v) for v in r] for r in df.head(max_rows).rows()],
                              "total": df.height})
    if op_id == "audit_benford_law" and rep.tables:
        t = rep.tables[0][1]
        digit = t.columns[0]
        out["chart"] = {"labels": [str(x) for x in t[digit].to_list()],
                        "actual": [float(x) for x in t["actual_pct"].to_list()],
                        "expected": [float(x) for x in t["expected_pct"].to_list()],
                        "unit": "%", "actualLabel": "Actual", "expectedLabel": "Benford expected"}
    return out


# Boolean columns that are findings although their names don't say "flag".
FINDING_COLUMNS = {"ap_exceeds_threshold", "rp_match", "going_concern_indicator"}


def is_flag_column(name: str, dtype) -> bool:
    lc = name.lower()
    return dtype == pl.Boolean and ("flag" in lc or lc.startswith("is_") or lc.endswith("_found")
                                    or "suspicious" in lc or "conflict" in lc or lc.startswith("rule_")
                                    or lc in FINDING_COLUMNS)


IMPORT_REJECTS = "__import_rejects__"
CONTRACT_FAILURES = "__contract__"
ROW_CHANGES = "__row_changes__"
FAILED_CHECKS = "__checks__"


def step_checks(dataset) -> List[Dict[str, Any]]:
    """Whole-dataset checks the dataset's steps ran (trial balance nets to
    zero, sample conclusion, ...), each {step, operation, name, passed, detail}."""
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    out = []
    made_by = (getattr(dataset, "metadata", None) or {}).get("source_metrics") or {}
    for c in made_by.get("checks", []) or []:
        op = getattr(dataset, "source_operation", None) or ""
        out.append({"step": 0, "operation": OPERATION_REGISTRY.get(op, {}).get("display_name", op) + " (made this dataset)",
                    "name": c.get("name", ""), "passed": bool(c.get("passed")), "detail": c.get("detail", "")})
    pipe = getattr(dataset, "transformation_pipeline", None)
    if pipe and pipe.steps and not any(getattr(st, "metrics", None) for st in pipe.steps):
        # Metrics are filled when the steps run; a project just loaded
        # hasn't run them yet (the result is cached afterwards).
        try:
            dataset.get_current_dataframe()
        except Exception:
            pass
    for i, st in enumerate(pipe.steps if pipe else []):
        if not getattr(st, "enabled", True):
            continue
        for c in (getattr(st, "metrics", None) or {}).get("checks", []) or []:
            out.append({"step": i + 1, "operation": OPERATION_REGISTRY.get(st.operation_id, {}).get("display_name", st.operation_id),
                        "name": c.get("name", ""), "passed": bool(c.get("passed")), "detail": c.get("detail", "")})
    return out


def completeness(dataset) -> str:
    """The dataset's completeness line ("N records in file · N loaded ·
    N rejected"), or "" when it wasn't imported through safe import."""
    from caatmaster.core.safe_import import ImportReport
    rep = ImportReport.from_dict(getattr(dataset, "import_report", None))
    return rep.statement() if rep else ""


def import_findings(datasets) -> List[Dict[str, Any]]:
    """Findings that come from importing and processing the data rather than
    from a test: rows an import could not load, data-contract checks that
    failed, and steps that changed the row count when they shouldn't have.
    `datasets` are Dataset objects. Listed before the tests' findings."""
    from caatmaster.core.safe_import import ImportReport
    from caatmaster.core.data_processor import row_change_note
    out = []
    for d in datasets:
        rep = ImportReport.from_dict(getattr(d, "import_report", None))
        rej = getattr(d, "rejected_rows", None)
        n = rej.height if isinstance(rej, pl.DataFrame) else (rep.rows_rejected if rep else 0)
        if n:
            total = rep.records_in_file if rep else n
            out.append({"dataset": d.name, "datasetId": d.id, "column": IMPORT_REJECTS, "kind": "import",
                        "label": "Rows the import could not load", "count": n, "total": total,
                        "share": n / max(total, 1), "step": 0, "op": "", "hasReport": False,
                        "detail": rep.statement() if rep else ""})
        failed = [c for c in (rep.contract_checks if rep else []) if not c.get("passed")]
        if failed:
            out.append({"dataset": d.name, "datasetId": d.id, "column": CONTRACT_FAILURES, "kind": "contract",
                        "label": "Data contract checks not met", "count": len(failed),
                        "total": len(rep.contract_checks), "share": len(failed) / max(len(rep.contract_checks), 1),
                        "step": 0, "op": "", "hasReport": False,
                        "detail": "; ".join(f"{c['name']}: {c.get('detail', '')}" for c in failed)})
        try:
            if getattr(d, "transformation_pipeline", None) is not None:
                d.get_current_dataframe()          # make sure every step has run
        except Exception:
            pass
        chk = step_checks(d)
        bad = [c for c in chk if not c["passed"]]
        if bad:
            out.append({"dataset": d.name, "datasetId": d.id, "column": FAILED_CHECKS, "kind": "check",
                        "label": "Checks not met", "count": len(bad), "total": len(chk),
                        "share": len(bad) / max(len(chk), 1), "step": bad[0]["step"], "op": "",
                        "hasReport": False,
                        "detail": "; ".join(f"{c['name']}: {c['detail']}" for c in bad)})
        steps = d.transformation_pipeline.steps if getattr(d, "transformation_pipeline", None) else []
        notes = [(i + 1, s, row_change_note(s)) for i, s in enumerate(steps)]
        warns = [(i, s, n) for i, s, n in notes if n and n[0] == "warning"]
        if warns:
            out.append({"dataset": d.name, "datasetId": d.id, "column": ROW_CHANGES, "kind": "rows",
                        "label": "Steps that changed the row count", "count": len(warns), "total": len(steps),
                        "share": len(warns) / max(len(steps), 1), "step": warns[0][0], "op": "",
                        "hasReport": False,
                        "detail": "; ".join(f"step {i}: {n[1]}" for i, s, n in warns)})
    return out


def import_finding_rows(dataset, column: str) -> Optional[pl.DataFrame]:
    """The rows behind an import finding, for the findings grid."""
    from caatmaster.core.safe_import import ImportReport
    if column == IMPORT_REJECTS:
        rej = getattr(dataset, "rejected_rows", None)
        return rej if isinstance(rej, pl.DataFrame) else pl.DataFrame(schema={"line": pl.Int64, "raw": pl.Utf8, "reason": pl.Utf8})
    if column == CONTRACT_FAILURES:
        rep = ImportReport.from_dict(getattr(dataset, "import_report", None))
        checks = rep.contract_checks if rep else []
        return pl.DataFrame([{"check": c["name"], "result": "met" if c.get("passed") else "NOT met",
                              "detail": c.get("detail", "")} for c in checks]) if checks else None
    if column == FAILED_CHECKS:
        chk = step_checks(dataset)
        return pl.DataFrame([{"step": c["step"], "test": c["operation"], "check": c["name"],
                              "result": "met" if c["passed"] else "NOT met", "detail": c["detail"]} for c in chk]) if chk else None
    if column == ROW_CHANGES:
        from caatmaster.core.data_processor import row_change_note
        steps = dataset.transformation_pipeline.steps if dataset.transformation_pipeline else []
        rows = []
        for i, s in enumerate(steps):
            n = row_change_note(s)
            rows.append({"step": i + 1, "operation": s.operation_id, "rows_in": s.rows_in, "rows_out": s.rows_out,
                         "note": n[1] if n else ""})
        return pl.DataFrame(rows) if rows else None
    return None


def drop_inherited(found: List[Dict[str, Any]], project) -> List[Dict[str, Any]]:
    """A flag a derived dataset carries over from a parent (through a join,
    a copy, a filter) is the parent's finding, not a new one: keep it once,
    where it was raised. A flag the dataset's own steps create stays."""
    out = []
    for f in found:
        d = project.datasets.get(f["datasetId"]) if project is not None else None
        if d is not None and not f.get("kind") and f.get("step", 0) == 0 and d.source_dataset_ids:
            parents = [project.datasets[p] for p in d.source_dataset_ids if p in project.datasets]
            inherited = False
            for p in parents:
                try:
                    if f["column"] in p.get_current_dataframe().columns:
                        inherited = True
                        break
                except Exception:
                    continue
            if inherited:
                continue
        out.append(f)
    return out


# What each flag means, in the auditor's words. Columns not listed read as
# their name; rule-library flags read as the rule's name.
FINDING_LABELS = {
    "ap_exceeds_threshold": "Differences from expectation above threshold",
    "rp_match": "Transactions with related parties",
    "going_concern_indicator": "Going concern indicator (Altman Z distress zone)",
    "se_flag": "Subsequent events to review",
    "conf_attention_flag": "Confirmations needing follow-up",
    "mus_misstatement_flag": "Misstatements found in the MUS sample",
    "attribute_deviation_flag": "Control deviations in the sample",
    "sox_attention_flag": "Control deficiencies needing attention",
    "sod_conflict_found": "Segregation of duties conflicts (unmitigated)",
    "access_review_flag": "Activity by terminated or inactive users",
    "ifrs16_booked_flag": "Lease liabilities that differ from the recalculation",
    "ifrs16_ibr_flag": "Lease discount rates outside the benchmark",
    "ifrs9_ecl_variance_flag": "Expected credit loss differs from management's",
    "ifrs_mapping_issue_flag": "Accounts to map or reclassify (IFRS)",
    "disclosure_flag": "Disclosed figures that differ from the statements",
    "tb_account_issue_flag": "Trial balance accounts with missing or repeated codes",
    "is_missing_sequence": "Gaps in the document number sequence",
    "is_duplicate": "Possible duplicates",
    "is_outlier": "Outliers",
    "is_round_number": "Unusually round amounts",
    "ias2_writedown_flag": "Inventory above net realisable value",
    "ias21_fx_rate_flag": "Exchange rates outside the benchmark",
    "ias37_trend_break_flag": "Provisions with a large year-on-year change",
    "ias37_unexplained_decrease_flag": "Provision decreases with no settlement",
    "ias12_recoverability_flag": "Deferred tax assets needing more profit than forecast",
    "ias36_flag": "Impairment tests needing growth above the benchmark",
    "ifrs15_premature_recognition_flag": "Revenue recognised before delivery",
    "ifrs15_cusum_flag": "Contracts with a sustained margin shift",
    "ifrs9_sicr_flag": "Loans with a significant increase in credit risk",
}


def finding_label(column: str) -> Optional[str]:
    if column in FINDING_LABELS:
        return FINDING_LABELS[column]
    if column.startswith("rule_"):
        try:
            from caatmaster.core.compliance_rule_library import RULE_LIBRARIES
            for lib in RULE_LIBRARIES.values():
                for r in lib["rules"]:
                    if f"rule_{r['id']}" == column:
                        return r["name"]
        except Exception:
            return None
    if column.endswith("_is_suspicious"):
        return f"Benford's law: {column[:-len('_is_suspicious')].replace('_', ' ')} digits off the expected pattern"
    return None


def findings(datasets: Iterable[Tuple[str, str, pl.DataFrame, list]]) -> List[Dict[str, Any]]:
    """datasets: (id, name, current frame, pipeline steps). Every flag column
    with flagged rows, largest first, with the step that created it."""
    out = []
    for ds_id, name, df, steps in datasets:
        for c, t in df.schema.items():
            if not is_flag_column(c, t):
                continue
            n = int(df[c].sum() or 0)
            if not n:
                continue
            step = next((i + 1 for i, s in enumerate(steps) if c in (getattr(s, "created_columns", None) or [])), 0)
            op = steps[step - 1].operation_id if step else ""
            row = {"dataset": name, "datasetId": ds_id, "column": c, "count": n, "total": df.height,
                   "share": n / max(df.height, 1), "step": step, "op": op, "hasReport": bool(op) and has_report(op)}
            lbl = finding_label(c)
            if lbl:
                row["label"] = lbl
            out.append(row)
    out.sort(key=lambda f: -f["count"])
    return out
