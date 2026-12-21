"""Operation forms for any front end (QML app, Excel add-in, ...):

- `fields(op_id)`: the operation's parameters as typed form fields
  (column, columns, conditions, roles, ...) derived from the registry's
  parameter_schema plus the wizard specs in operation_wizards.py
- `operation_info(op_id, frame)`: fields with sensible initial values
- `coerce(op_id, values)`: form values -> engine params (validates required
  fields, fills schema defaults, parses lists/JSON/mappings)
- `run(...)`: run one operation on a frame without touching a pipeline
  (two-dataset operations included), for previews and "new dataset" output
- `describe_step(op_id, params)`: one-line plain-language step summary

Toolkit-free: no Qt, no Excel.
"""
from __future__ import annotations

import json
import re
import math
from typing import Any, Callable, Dict, List, Optional

import polars as pl

CATEGORY_LABELS = {
    "column": "Columns", "text": "Text", "math": "Number", "datetime": "Date & time", "split": "Split",
    "table": "Rows & tables", "pivot": "Pivot", "statistics": "Statistics", "audit": "Audit tests",
    "financial": "Financial & IFRS", "ml": "Machine learning", "ai": "AI", "sql": "SQL",
}
# Operations whose result is a new dataset built from two or more datasets.
MULTI_DATASET_OPS = {"join_datasets", "append_datasets", "compare_datasets", "fuzzy_match_datasets", "split_sheet"}
# Operation types that reshape the table: their result defaults to a new dataset.
RESHAPING_TYPES = {"aggregate", "pivot"}
# Column params that refer to the *right* dataset of a two-dataset operation.
RIGHT_COLUMN_PARAMS = {"right_key", "right_column"}
CONDITION_OPERATORS = ["==", "!=", ">", ">=", "<", "<=", "contains", "not_contains", "starts_with",
                       "ends_with", "is_null", "is_not_null", "in_list", "between"]


def _registry():
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    return OPERATION_REGISTRY


def _type_value(t) -> str:
    return getattr(t, "value", str(t))


def op_kind(op_id: str) -> str:
    """'dataset' (creates a dataset from several), 'wizard', 'ai' or 'step'."""
    d = _registry()[op_id]
    if op_id in MULTI_DATASET_OPS:
        return "dataset"
    if d.get("requires_specific_dialog"):
        return "wizard"
    if d["category"] == "ai":
        return "ai"
    return "step"


def column_kinds(frame: pl.DataFrame) -> Dict[str, str]:
    return {c: ("num" if t.is_numeric() else "date" if t in (pl.Date, pl.Datetime) else
                "bool" if t == pl.Boolean else "text") for c, t in frame.schema.items()}


def operation_info(op_id: str, frame: Optional[pl.DataFrame] = None) -> Dict[str, Any]:
    from caatmaster.services.operation_wizards import SPECS, guess_roles
    d = _registry()[op_id]
    fs = fields(op_id)
    if frame is not None:
        kinds = column_kinds(frame)
        for f in fs:
            if f["kind"] == "roles":
                f["default"] = guess_roles(f["roles"], list(frame.columns), kinds)
    return {"id": op_id, "name": d["display_name"],
            "description": SPECS.get(op_id, {}).get("intro") or d.get("description", ""),
            "category": d["category"], "categoryLabel": CATEGORY_LABELS.get(d["category"], d["category"].title()),
            "kind": op_kind(op_id),
            "defaultNewDataset": _type_value(d["type"]) in RESHAPING_TYPES or op_id in MULTI_DATASET_OPS,
            "createsColumns": bool(d.get("creates_columns")), "fields": fs}


def describe_step(op: str, p: dict) -> str:
    """Plain-language summary of a step for applied-steps lists and reports."""
    if op == "split_columns_by_delimiter":
        d = p.get("custom_delimiter") if p.get("delimiter") == "custom" else p.get("delimiter")
        where = "first" if p.get("max_splits") == 1 else "every"
        return f"{p.get('column')} at “{d}” · {where} delimiter"
    if op == "rename_columns":
        return ", ".join(f"{r['old_name']} → {r['new_name']}" for r in p.get("renames", []))
    if p.get("conditions") and isinstance(p["conditions"], list):
        def fmt(c):
            v = c.get("value", "")
            v = ", ".join(map(str, v)) if isinstance(v, list) else (f"{v:,}" if isinstance(v, (int, float)) else str(v))
            return f"{c.get('column')} {c.get('operator', '').replace('_', ' ')} {v}".strip()
        joiner = f" {p.get('combine_operator', 'AND')} "
        return joiner.join(fmt(c) for c in p["conditions"] if isinstance(c, dict))
    if op == "sql_query":
        q = " ".join(str(p.get("query", "")).split())
        return q[:80] + ("…" if len(q) > 80 else "")
    schema = _registry().get(op, {}).get("parameter_schema", {})
    parts = []
    for k, v in p.items():
        if v in (None, "", -1, [], {}) or (k in schema and schema[k].get("default") == v and k != "column"):
            continue
        label = schema.get(k, {}).get("label", k.replace("_", " "))
        if isinstance(v, list):
            v = ", ".join(str(x) if not isinstance(x, dict) else "…" for x in v[:4]) + ("…" if len(v) > 4 else "")
        elif isinstance(v, dict):
            v = ", ".join(f"{a}={b}" for a, b in list(v.items())[:3])
        parts.append(f"{label}: {v}" if k not in ("column",) else str(v))
    return " · ".join(parts)


def fields(op_id: str) -> List[Dict[str, Any]]:
    schema = _registry()[op_id]["parameter_schema"]
    has_right = "right_dataset" in schema
    out = []
    for key, p in schema.items():
        t = p.get("type", "string")
        f = {"key": key, "label": p.get("label", key.replace("_", " ").title()), "required": bool(p.get("required")),
             "placeholder": p.get("placeholder", ""), "help": p.get("description", ""),
             "options": [str(o) for o in p.get("options", [])], "default": p.get("default")}
        if key == "datasets" and op_id == "split_sheet":
            continue  # produced by the operation itself
        if key == "right_dataset":
            kind = "dataset"
        elif key == "source_datasets":
            kind = "datasets"
        elif has_right and key in RIGHT_COLUMN_PARAMS:
            kind = "rightColumn"
        elif t == "column" or (op_id == "split_sheet" and key == "column"):
            kind = "column"
        elif t == "list[column]" or (has_right and t.startswith("list[str") and "column" in key):
            kind = "columns"
        elif op_id == "compare_datasets" and key in ("key_columns", "compare_columns"):
            kind = "columns"
        elif t == "bool":
            kind = "bool"
        elif t in ("int",):
            kind = "int"
        elif t in ("float", "number"):
            kind = "float"
        elif t == "list[dict]" and key == "conditions":
            kind = "conditions"
            f["options"] = CONDITION_OPERATORS
        elif t == "list[dict]" and key == "renames":
            kind = "renames"
        elif t == "dict" and key in ("mapping", "account_concept_map") and op_id == "map_column_values":
            kind = "mapping"
        elif t in ("list[str]", "list[string]") and f["options"]:
            kind = "multiselect"
        elif t in ("list[str]", "list[string]", "list"):
            kind = "tags"
        elif t in ("list[float]", "list[int]"):
            kind = "numbers"
        elif t in ("dict", "list[dict]"):
            kind = "json"
        elif t == "text" or key in ("query", "condition", "expression", "formula", "prompt"):
            kind = "longtext"
        elif f["options"]:
            kind = "select"
        else:
            kind = "text"
        f["kind"] = kind
        d = f["default"]
        if isinstance(d, (list, dict)):
            f["default"] = json.dumps(d) if kind == "json" else d
        out.append(f)
    from caatmaster.services.operation_wizards import apply_spec
    return apply_spec(op_id, out)


def coerce(op_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    by_key = {f["key"]: f for f in fields(op_id)}
    params: Dict[str, Any] = {}
    for key, f in by_key.items():
        v = values.get(key)
        kind = f["kind"]
        empty = v is None or v == "" or v == [] or (isinstance(v, str) and not v.strip())
        if empty and f.get("default") not in (None, "", [], {}):
            v, empty = f["default"], False      # same defaults the form would have shown
        if empty:
            if f["required"] and kind != "bool":
                raise ValueError(f"{f['label']} is required")
            continue
        if kind in ("int", "float") and isinstance(v, str) and re.match(r"^\s*\{\{\s*[A-Za-z_]\w*\s*\}\}\s*$", v):
            v = v.strip()                       # {{parameter}}: resolved when the step runs
        elif kind == "int":
            v = int(float(v))
        elif kind == "float":
            v = float(v)
        elif kind == "bool":
            v = bool(v)
        elif kind in ("columns", "datasets", "multiselect"):
            v = [str(x) for x in (v if isinstance(v, list) else [v])]
        elif kind == "tags":
            v = [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else [str(x) for x in v]
        elif kind == "numbers":
            items = [x.strip() for x in str(v).split(",") if x.strip()] if not isinstance(v, list) else v
            conv = int if _registry()[op_id]["parameter_schema"][key]["type"] == "list[int]" else float
            v = [math.inf if str(x).lower() in ("inf", "infinity", "∞") else conv(x) for x in items]
        elif kind == "json":
            v = json.loads(v) if isinstance(v, str) else v
        elif kind == "conditions":
            v = [dict(c) for c in v if c.get("column")]
            for c in v:
                if c.get("operator") in ("in_list",) and isinstance(c.get("value"), str):
                    c["value"] = [x.strip() for x in c["value"].split(",") if x.strip()]
                if c.get("operator") == "between" and isinstance(c.get("value"), str):
                    c["value"] = [x.strip() for x in c["value"].split(",")][:2]
            if not v and f["required"]:
                raise ValueError("Add at least one condition")
        elif kind == "renames":
            v = [{"old_name": r["old_name"], "new_name": r["new_name"]} for r in v
                 if r.get("old_name") and r.get("new_name")]
        elif kind == "mapping":
            v = {str(r["from"]): r["to"] for r in v if str(r.get("from", "")) != ""} if isinstance(v, list) else v
        elif kind == "table":
            from caatmaster.services.operation_wizards import coerce_table
            v = coerce_table(f.get("columns", []), v if isinstance(v, list) else [])
            if f["required"] and not v:
                raise ValueError(f"{f['label']} is required")
        elif kind in ("roles", "numbermap", "conflicts", "ifrsmap"):
            from caatmaster.services.operation_wizards import coerce as _wcoerce
            v = _wcoerce(kind, v)
            if f["required"] and not v:
                raise ValueError(f"{f['label']} is required")
            if kind == "roles":
                missing = [r["label"] for r in f.get("roles", []) if r["required"] and not v.get(r["key"])]
                if missing:
                    raise ValueError("Map " + ", ".join(missing))
        else:
            v = str(v)
        params[key] = v
    return params


def run(op_id: str, params: Dict[str, Any], frame: pl.DataFrame, *,
        dataset_frame: Callable[[str], Optional[pl.DataFrame]] = lambda name: None,
        parameters: Optional[Dict[str, Any]] = None, ai_manager=None, metrics: Optional[Dict[str, Any]] = None):
    """Run one operation on `frame` without changing any pipeline.
    `metrics`, if given, receives the step's metrics (its checks and
    summary), which a dataset made by this operation keeps.

    Returns (dataframe, [(name, df), ...]): a result frame, or for Split Sheet
    the list of new datasets. `dataset_frame(name)` resolves the other
    dataset of two-dataset operations."""
    from caatmaster.core.data_processor import DataProcessor
    dp = DataProcessor()
    if op_id in MULTI_DATASET_OPS:
        if op_id == "split_sheet":
            return None, dp.split_sheet(frame, params["column"])
        if op_id == "append_datasets":
            others = [dataset_frame(n) for n in params.get("source_datasets", [])]
            dfs = [frame] + [d for d in others if d is not None]
            return dp.append_datasets(dfs, params.get("align_columns", True), params.get("fill_missing", True)), []
        rdf = dataset_frame(params.get("right_dataset", ""))
        if rdf is None:
            raise ValueError("Choose the dataset to combine with")
        if op_id == "join_datasets":
            return dp.join_datasets(frame, rdf, params["left_key"], params["right_key"],
                                    params.get("join_type", "left"), params.get("suffix", "_right")), []
        if op_id == "compare_datasets":
            return dp.compare_datasets(frame, rdf, params["key_columns"], params.get("compare_columns")), []
        return dp.fuzzy_match_datasets(frame, rdf, params["left_column"], params["right_column"],
                                       params.get("threshold", 0.8),
                                       max_matches_per_row=params.get("max_matches_per_row", 1)), []
    # same parameter substitution and AI wiring a pipeline step would get
    from caatmaster.core.data_processor import TransformationPipeline
    tmp = TransformationPipeline(frame)
    tmp.set_parameters(parameters or {})
    tmp.ai_manager = ai_manager
    tmp.add_step(op_id, params)
    out = tmp.apply()
    if metrics is not None:
        metrics.update(getattr(tmp.steps[0], "metrics", None) or {})
    return out, []
