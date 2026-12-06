"""Operations: the catalogue of engine operations, the schema-driven form
description the QML OperationDialog renders, parameter coercion, live
preview and apply (as a pipeline step or as a new dataset).

Mixed into Backend; relies on Backend's project/dataset/pipeline state.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Dict, List

import polars as pl
from PySide6.QtCore import Property, QObject, Signal, Slot

from .models import DictListModel, PolarsTableModel, column_profiles

CATEGORY_LABELS = {
    "column": "Columns", "text": "Text", "math": "Number", "datetime": "Date & time", "split": "Split",
    "table": "Rows & tables", "pivot": "Pivot", "statistics": "Statistics", "audit": "Audit tests",
    "financial": "Financial & IFRS", "ml": "Machine learning", "ai": "AI", "sql": "SQL",
}
CATEGORY_ICONS = {
    "column": "columns", "text": "text", "math": "hash", "datetime": "calendar", "split": "split",
    "table": "rows", "pivot": "table", "statistics": "chart", "audit": "flag", "financial": "file",
    "ml": "sparkle", "ai": "sparkle", "sql": "code",
}
# Operations whose result is a new dataset built from two or more datasets.
MULTI_DATASET_OPS = {"join_datasets", "append_datasets", "compare_datasets", "fuzzy_match_datasets", "split_sheet"}
# Operations that summarise the table into a different shape: default to a new dataset.
RESHAPING_TYPES = {"aggregate", "pivot"}
# Column params that refer to the *right* dataset of a two-dataset operation.
RIGHT_COLUMN_PARAMS = {"right_key", "right_column"}

CONDITION_OPERATORS = ["==", "!=", ">", ">=", "<", "<=", "contains", "not_contains", "starts_with",
                       "ends_with", "is_null", "is_not_null", "in_list", "between"]


def _type_value(t) -> str:
    return getattr(t, "value", str(t))


class OpsMixin(QObject):
    opPreviewChanged = Signal()

    def _init_ops(self):
        self.opPreview = PolarsTableModel(parent=self)
        self._op_profiles: List[Dict[str, Any]] = []
        self._op_report = None
        self._op_preview_info: Dict[str, Any] = {}
        self._op_preview_error = ""

    # ------------------------------------------------------------ catalogue
    @Property("QVariantList", constant=True)
    def operations(self):
        out = []
        for op_id, d in self._registry.items():
            out.append({"id": op_id, "name": d["display_name"], "category": d["category"],
                        "categoryLabel": CATEGORY_LABELS.get(d["category"], d["category"].title()),
                        "icon": CATEGORY_ICONS.get(d["category"], "sparkle"),
                        "description": d.get("description", ""), "kind": self._op_kind(op_id)})
        order = list(CATEGORY_LABELS)
        out.sort(key=lambda o: (order.index(o["category"]) if o["category"] in order else 99, o["name"]))
        return out

    @Property("QVariantList", constant=True)
    def operationCategories(self):
        cats = []
        for c, label in CATEGORY_LABELS.items():
            n = sum(1 for d in self._registry.values() if d["category"] == c)
            if n:
                cats.append({"key": c, "label": label, "icon": CATEGORY_ICONS.get(c, "sparkle"), "count": n})
        return cats

    def _op_kind(self, op_id: str) -> str:
        d = self._registry[op_id]
        if op_id in MULTI_DATASET_OPS:
            return "dataset"
        if d.get("requires_specific_dialog"):
            return "wizard"
        if d["category"] == "ai":
            return "ai"
        return "step"

    @Slot(str, result="QVariantMap")
    def operationInfo(self, op_id: str):
        d = self._registry.get(op_id)
        if not d:
            return {}
        reshape = _type_value(d["type"]) in RESHAPING_TYPES
        from .wizards import SPECS, guess_roles
        fields = self._fields(op_id)
        kinds = {c: ("num" if t.is_numeric() else "date" if t in (pl.Date, pl.Datetime) else "text") for c, t in self._frame.schema.items()}
        for f in fields:
            if f["kind"] == "roles":
                f["default"] = guess_roles(f["roles"], list(self._frame.columns), kinds)
        return {"id": op_id, "name": d["display_name"],
                "description": SPECS.get(op_id, {}).get("intro") or d.get("description", ""),
                "category": CATEGORY_LABELS.get(d["category"], d["category"]),
                "icon": CATEGORY_ICONS.get(d["category"], "sparkle"), "kind": self._op_kind(op_id),
                "defaultNewDataset": reshape or op_id in MULTI_DATASET_OPS,
                "createsColumns": bool(d.get("creates_columns")), "fields": fields}

    # ------------------------------------------------------------ form description
    def _fields(self, op_id: str) -> List[Dict[str, Any]]:
        schema = self._registry[op_id]["parameter_schema"]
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
        from .wizards import apply_spec
        return apply_spec(op_id, out)

    @Slot(str, result="QVariantList")
    def datasetColumns(self, name: str):
        ds = self._dataset_by_name(name)
        if not ds:
            return []
        try:
            return list(ds.get_current_dataframe().columns)
        except Exception:
            return []

    def _dataset_by_name(self, name: str):
        if not self.project:
            return None
        return next((d for d in self.project.list_datasets() if d.name == name), None)

    @Slot(str, result="QVariantList")
    def columnValues(self, column: str):
        """Distinct values of a column (up to 500) for value pickers."""
        if column not in self._frame.columns:
            return []
        s = self._frame[column].drop_nulls().cast(pl.Utf8).unique().sort().head(500)
        return s.to_list()

    # ------------------------------------------------------------ coercion
    def _coerce(self, op_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        fields = {f["key"]: f for f in self._fields(op_id)}
        params: Dict[str, Any] = {}
        for key, f in fields.items():
            v = values.get(key)
            kind = f["kind"]
            empty = v is None or v == "" or v == [] or (isinstance(v, str) and not v.strip())
            if empty and f.get("default") not in (None, "", [], {}):
                v, empty = f["default"], False      # same defaults the form would have shown
            if empty:
                if f["required"] and kind != "bool":
                    raise ValueError(f"{f['label']} is required")
                continue
            if kind == "int":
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
                conv = int if self._registry[op_id]["parameter_schema"][key]["type"] == "list[int]" else float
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
            elif kind in ("roles", "numbermap", "conflicts"):
                from .wizards import coerce
                v = coerce(kind, v)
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

    # ------------------------------------------------------------ run
    def _run(self, op_id: str, params: Dict[str, Any], frame: pl.DataFrame):
        """Returns (dataframe, [(name, df), ...] extra datasets)."""
        from core.data_processor import DataProcessor
        dp = DataProcessor()
        if op_id in MULTI_DATASET_OPS:
            if op_id == "split_sheet":
                return None, dp.split_sheet(frame, params["column"])
            if op_id == "append_datasets":
                others = [self._dataset_by_name(n) for n in params.get("source_datasets", [])]
                dfs = [frame] + [d.get_current_dataframe() for d in others if d]
                return dp.append_datasets(dfs, params.get("align_columns", True), params.get("fill_missing", True)), []
            right = self._dataset_by_name(params.get("right_dataset", ""))
            if right is None:
                raise ValueError("Choose the dataset to combine with")
            rdf = right.get_current_dataframe()
            if op_id == "join_datasets":
                return dp.join_datasets(frame, rdf, params["left_key"], params["right_key"],
                                        params.get("join_type", "left"), params.get("suffix", "_right")), []
            if op_id == "compare_datasets":
                return dp.compare_datasets(frame, rdf, params["key_columns"], params.get("compare_columns")), []
            return dp.fuzzy_match_datasets(frame, rdf, params["left_column"], params["right_column"],
                                           params.get("threshold", 0.8),
                                           max_matches_per_row=params.get("max_matches_per_row", 1)), []
        if self.pipeline is not None:
            # same parameter substitution and AI wiring the pipeline would use
            tmp = self._Pipeline(frame)
            tmp.set_parameters(self.pipeline.parameters)
            tmp.ai_manager = getattr(self.pipeline, "ai_manager", None)
            tmp.add_step(op_id, params)
            return tmp.apply(), []
        return dp.apply_operation(frame, op_id, params), []

    @Slot(str, "QVariantMap")
    def previewOperation(self, op_id: str, values):
        self._op_preview_error = ""
        self._op_preview_info = {}
        try:
            params = self._coerce(op_id, dict(values))
            frame = self._frame
            is_ai = self._registry[op_id]["category"] == "ai"
            sampled = (frame.height > 200_000 and op_id not in MULTI_DATASET_OPS) or is_ai
            if is_ai:
                frame = frame.head(10)       # each row is an LLM call: preview a handful only
            elif sampled:
                frame = frame.head(20_000)
            t0 = time.perf_counter()
            out, extra = self._run(op_id, params, frame)
            ms = (time.perf_counter() - t0) * 1000
            if out is None and extra:
                names = [str(n) for n, _ in extra]
                out = pl.DataFrame({"New dataset": names, "Rows": [d.height for _, d in extra]})
            before = set(frame.columns)
            new_cols = [c for c in out.columns if c not in before]
            removed = [c for c in frame.columns if c not in out.columns]
            self.opPreview.set_frame(out.head(200), new_cols)
            self._op_profiles = column_profiles(out, new_cols)
            self._op_report = None
            from . import reports
            if reports.has_report(op_id) and not extra:
                metrics = {}
                try:
                    self._op_report = reports.build(op_id, out, params, metrics)
                except Exception as e:
                    self._op_report = {"title": "Report unavailable", "summary": [], "tables": [], "notes": [str(e)], "chart": None, "verdict": ""}
            self._op_preview_info = {
                "rowsBefore": frame.height, "rowsAfter": out.height, "colsBefore": frame.width,
                "colsAfter": out.width, "newColumns": new_cols, "removedColumns": removed,
                "ms": round(ms), "sampled": sampled, "sampleRows": frame.height, "datasets": len(extra)}
        except Exception as e:
            self.opPreview.set_frame(pl.DataFrame())
            self._op_profiles = []
            self._op_report = None
            self._op_preview_error = str(e)
        self.opPreviewChanged.emit()

    @Slot()
    def clearOpPreview(self):
        self._op_preview_info, self._op_preview_error, self._op_profiles, self._op_report = {}, "", [], None
        self.opPreview.set_frame(pl.DataFrame())
        self.opPreviewChanged.emit()

    @Property("QVariant", notify=opPreviewChanged)
    def opReport(self):
        return self._op_report

    @Property("QVariantMap", notify=opPreviewChanged)
    def opPreviewInfo(self):
        return self._op_preview_info

    @Property(str, notify=opPreviewChanged)
    def opPreviewError(self):
        return self._op_preview_error

    @Property("QVariantList", notify=opPreviewChanged)
    def opPreviewColumnProfiles(self):
        return self._op_profiles

    @Slot(str, "QVariantMap", bool, str, result=bool)
    def applyOperation(self, op_id: str, values, as_new_dataset: bool, new_name: str):
        if not self.dataset:
            self.toast.emit("Open or import a dataset first", "info")
            return False
        label = self._registry[op_id]["display_name"]
        try:
            params = self._coerce(op_id, dict(values))
            if op_id in MULTI_DATASET_OPS or as_new_dataset:
                out, extra = self._run(op_id, params, self._frame)
                src = [self.dataset.id]
                if params.get("right_dataset"):
                    r = self._dataset_by_name(params["right_dataset"])
                    if r:
                        src.append(r.id)
                if extra:
                    for n, df in extra:
                        self.add_derived_dataset(f"{self.dataset.name}_{n}", df, src[:1], op_id)
                    self.toast.emit(f"{label}: created {len(extra)} datasets", "success")
                else:
                    name = new_name.strip() or f"{self.dataset.name}_{op_id.split('_')[0]}"
                    ds = self.add_derived_dataset(name, out, src, op_id)
                    self.toast.emit(f"{label}: created {ds.name} · {out.height:,} rows", "success")
            else:
                self.add_step(op_id, params)
            return True
        except Exception as e:
            self.toast.emit(f"{label} failed: {e}", "error")
            return False
