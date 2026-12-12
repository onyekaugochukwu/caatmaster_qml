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


def has_report(op_id: str) -> bool:
    from caatmaster.core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
    return op_id in AUDIT_REPORT_BUILDERS or op_id in ML_REPORT_BUILDERS_WITH_METRICS


def build(op_id: str, result: pl.DataFrame, params: dict, metrics: Optional[dict] = None,
          max_rows: int = 50) -> Optional[Dict[str, Any]]:
    from caatmaster.core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
    if op_id in AUDIT_REPORT_BUILDERS:
        rep = AUDIT_REPORT_BUILDERS[op_id](result, params)
    elif op_id in ML_REPORT_BUILDERS_WITH_METRICS:
        rep = ML_REPORT_BUILDERS_WITH_METRICS[op_id](result, params, metrics or {})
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


def is_flag_column(name: str, dtype) -> bool:
    lc = name.lower()
    return dtype == pl.Boolean and ("flag" in lc or lc.startswith("is_") or lc.endswith("_found")
                                    or "suspicious" in lc or "conflict" in lc)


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
            out.append({"dataset": name, "datasetId": ds_id, "column": c, "count": n, "total": df.height,
                        "share": n / max(df.height, 1), "step": step, "op": op, "hasReport": bool(op) and has_report(op)})
    out.sort(key=lambda f: -f["count"])
    return out
