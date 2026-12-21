"""Operations: the catalogue of engine operations, the schema-driven form
description the QML OperationDialog renders, parameter coercion, live
preview and apply (as a pipeline step or as a new dataset).

Mixed into Backend; relies on Backend's project/dataset/pipeline state.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Dict, List, Optional

import polars as pl
from PySide6.QtCore import Property, QObject, Signal, Slot

from .models import DictListModel, PolarsTableModel, column_profiles

from caatmaster.services import operation_forms as forms
from caatmaster.services.operation_forms import CATEGORY_LABELS, MULTI_DATASET_OPS  # noqa: F401
CATEGORY_ICONS = {
    "column": "columns", "text": "text", "math": "hash", "datetime": "calendar", "split": "split",
    "table": "rows", "pivot": "table", "statistics": "chart", "audit": "flag", "financial": "file",
    "ml": "sparkle", "ai": "sparkle", "sql": "code",
}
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
        return forms.op_kind(op_id)

    @Slot(str, result="QVariantMap")
    def operationInfo(self, op_id: str):
        if op_id not in self._registry:
            return {}
        info = forms.operation_info(op_id, self._frame)
        info["category"] = info["categoryLabel"]
        info["icon"] = CATEGORY_ICONS.get(self._registry[op_id]["category"], "sparkle")
        return info

    def _fields(self, op_id: str) -> List[Dict[str, Any]]:
        return forms.fields(op_id)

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

    # ------------------------------------------------------------ coercion / run (engine)
    def _coerce(self, op_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        return forms.coerce(op_id, values)

    def _run(self, op_id: str, params: Dict[str, Any], frame: pl.DataFrame, metrics: Optional[Dict[str, Any]] = None):
        """Returns (dataframe, [(name, df), ...] extra datasets)."""
        def other(name):
            d = self._dataset_by_name(name)
            return d.get_current_dataframe() if d else None
        p = self.pipeline
        return forms.run(op_id, params, frame, dataset_frame=other,
                         parameters=p.parameters if p else {}, ai_manager=getattr(p, "ai_manager", None), metrics=metrics)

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
            run_metrics: Dict[str, Any] = {}
            out, extra = self._run(op_id, params, frame, run_metrics)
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
                metrics = run_metrics          # the checks and figures the step computed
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
                metrics: Dict[str, Any] = {}
                out, extra = self._run(op_id, params, self._frame, metrics)
                src = [self.dataset.id]
                refs = {}
                for nm in ([params["right_dataset"]] if params.get("right_dataset") else []) + list(params.get("source_datasets") or []):
                    r = self._dataset_by_name(nm)
                    if r:
                        refs[nm] = r.id
                        if r.id not in src:
                            src.append(r.id)
                if extra:
                    for n, df in extra:
                        self.add_derived_dataset(f"{self.dataset.name}_{n}", df, src[:1], op_id, dict(params), str(n))
                    self.toast.emit(f"{label}: created {len(extra)} datasets", "success")
                else:
                    name = new_name.strip() or f"{self.dataset.name}_{op_id.split('_')[0]}"
                    recipe = dict(params)
                    if refs:
                        recipe["__datasets__"] = refs
                    ds = self.add_derived_dataset(name, out, src, op_id, recipe)
                    from caatmaster.core.data_processor import plain_metrics
                    ds.metadata["source_metrics"] = plain_metrics(metrics)
                    self.datasetChanged.emit()
                    self.toast.emit(f"{label}: created {ds.name} · {out.height:,} rows", "success")
            else:
                self.add_step(op_id, params)
            return True
        except Exception as e:
            self.toast.emit(f"{label} failed: {e}", "error")
            return False
