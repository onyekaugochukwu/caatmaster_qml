"""Analysis reports from the engine's report builders (core/report_builders.py),
converted to plain data for QML, plus findings (flag columns) across datasets."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import polars as pl

from .models import format_value


def has_report(op_id: str) -> bool:
    from core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
    return op_id in AUDIT_REPORT_BUILDERS or op_id in ML_REPORT_BUILDERS_WITH_METRICS


def build(op_id: str, result: pl.DataFrame, params: dict, metrics: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    from core.report_builders import AUDIT_REPORT_BUILDERS, ML_REPORT_BUILDERS_WITH_METRICS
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
                              "rows": [[format_value(v, isinstance(v, (int, float))) for v in r] for r in df.head(50).rows()],
                              "total": df.height})
    if op_id == "audit_benford_law" and rep.tables:
        t = rep.tables[0][1]
        digit = t.columns[0]
        out["chart"] = {"labels": [str(x) for x in t[digit].to_list()],
                        "actual": [float(x) for x in t["actual_pct"].to_list()],
                        "expected": [float(x) for x in t["expected_pct"].to_list()],
                        "unit": "%", "actualLabel": "Actual", "expectedLabel": "Benford expected"}
    return out


def findings(project, active_id: str, active_frame: pl.DataFrame) -> List[Dict[str, Any]]:
    """Every boolean flag column (is_*, *flag*, *_found, *suspicious*) with flagged rows, per dataset."""
    out = []
    if not project:
        return out
    for d in project.list_datasets():
        try:
            df = active_frame if d.id == active_id else d.get_current_dataframe()
        except Exception:
            continue
        steps = d.transformation_pipeline.steps if d.transformation_pipeline else []
        for c, t in df.schema.items():
            lc = c.lower()
            if t != pl.Boolean or not ("flag" in lc or lc.startswith("is_") or lc.endswith("_found") or "suspicious" in lc or "conflict" in lc):
                continue
            n = int(df[c].sum() or 0)
            if not n:
                continue
            step = next((i + 1 for i, s in enumerate(steps) if c in (getattr(s, "created_columns", None) or [])), 0)
            op = steps[step - 1].operation_id if step else ""
            out.append({"dataset": d.name, "datasetId": d.id, "column": c, "count": n, "total": df.height,
                        "share": n / max(df.height, 1), "step": step, "op": op, "hasReport": bool(op) and has_report(op)})
    out.sort(key=lambda f: -f["count"])
    return out
