"""Backend object exposed to QML as ``backend``: the bridge between the
QML screens and the real CaatMaster engine (core/, services/)."""
from __future__ import annotations

import random
import re
import time
from datetime import date, timedelta
from typing import Any, Dict, List

import polars as pl
from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQuick import QQuickTextDocument

from .models import DictListModel, PolarsTableModel, column_profiles
from .sql_highlighter import SqlHighlighter


def sample_journal(n: int = 2000, seed: int = 7) -> pl.DataFrame:
    """A realistic GL journal for the prototype (fictional company)."""
    rng = random.Random(seed)
    accounts = ["4000 Revenue", "5000 COGS", "6000 Salaries", "6100 Travel", "6200 Repairs",
                "6300 Marketing", "6400 Consulting", "6500 Rent", "7100 Bank charges"]
    desc = {
        "4000 Revenue": ["Invoice 88213", "Invoice 88240", "Invoice 88302"],
        "5000 COGS": ["Inventory issue – Ikeja", "Inventory issue – Apapa"],
        "6000 Salaries": ["January payroll", "Overtime – warehouse"],
        "6100 Travel": ["Lagos–Abuja flights", "Per diem – audit team", "Hotel – Abuja"],
        "6200 Repairs": ["Generator service", "Roof leak – warehouse"],
        "6300 Marketing": ["Billboard – Lekki", "Radio campaign"],
        "6400 Consulting": ["Advisory retainer – Q1", "IT advisory"],
        "6500 Rent": ["Office rent – VI", "Warehouse rent"],
        "7100 Bank charges": ["Transfer fees"],
    }
    users = ["t.adeyemi", "c.nwosu", "s.okoro", "f.uche", "m.ibe"]
    rows = []
    for i in range(n):
        acct = rng.choice(accounts)
        amount = round(10 ** rng.uniform(2, 6.9), 2)
        if acct == "6400 Consulting" and rng.random() < 0.25:
            amount = round(rng.uniform(4_500_000, 4_999_999), 2)
        if rng.random() < 0.05:
            amount = -amount
        poster = rng.choice(users)
        approver = poster if rng.random() < 0.02 else rng.choice([u for u in users if u != poster])
        if rng.random() < 0.006:
            approver = None
        rows.append((f"JE-{104000 + i}", date(2026, 1, 1) + timedelta(days=i * 365 // n), acct,
                     rng.choice(desc[acct]), amount, poster, approver))
    return pl.DataFrame(rows, schema=["JE_ID", "Posting_Date", "Account", "Description", "Amount",
                                      "Posted_By", "Approved_By"], orient="row")


class Backend(QObject):
    datasetChanged = Signal()
    previewChanged = Signal()
    sqlChanged = Signal()
    toast = Signal(str, str)  # message, kind

    def __init__(self, theme_colors_getter, parent=None):
        super().__init__(parent)
        from core.data_processor import TransformationPipeline
        from core.operation_registry import OPERATION_REGISTRY

        self._registry = OPERATION_REGISTRY
        self._Pipeline = TransformationPipeline
        self._colors = theme_colors_getter
        self._highlighters: List[SqlHighlighter] = []

        self.grid = PolarsTableModel(parent=self)
        self.profiles = DictListModel(["name", "badge", "kind", "valid", "note", "warn", "isNew"], self)
        self.steps = DictListModel(["n", "title", "detail", "latest"], self)
        self.datasets = DictListModel(["name", "rows", "derived", "active"], self)
        self.preview = DictListModel(["before", "parts", "after1", "after2", "split"], self)
        self.sqlResult = PolarsTableModel(parent=self)
        self.sqlProfiles = DictListModel(["name", "badge", "kind", "valid", "note", "warn", "isNew"], self)

        self._pipeline = self._Pipeline(sample_journal())
        self._pipeline.set_parameters({"sod_threshold": 1_000_000, "materiality": 25_000_000})
        self._preview_stats = {"split": 0, "unsplit": 0}
        self._sql_info = ""
        self._sql_error = ""
        self._selection = ""
        self._highlight: List[str] = []
        self._refresh()

    # ------------------------------------------------------------ state
    def _refresh(self, highlight: List[str] = None):
        self._highlight = list(highlight or [])
        df = self._pipeline.apply()
        self.grid.set_frame(df, highlight)
        self.profiles.set_items(column_profiles(df, highlight))
        names = {"split_columns_by_delimiter": "Split column", "change_dtype": "Changed type",
                 "filter_rows": "Filtered rows", "audit_flag_rows": "Flag rows", "rename_columns": "Renamed columns"}
        steps = [{"n": 1, "title": "Source", "detail": f"GL_Journal.csv · {self._pipeline.original_df.height:,} rows", "latest": False}]
        for s in self._pipeline.steps:
            label = self._registry.get(s.operation_id, {}).get("display_name", s.operation_id)
            detail = self._describe_step(s.operation_id, s.params)
            steps.append({"n": len(steps) + 1, "title": names.get(s.operation_id, label), "detail": detail, "latest": False})
        steps[-1]["latest"] = True
        self.steps.set_items(steps)
        self.datasets.set_items([
            {"name": "GL_Journal_FY2026", "rows": f"{df.height:,}", "derived": False, "active": True},
            {"name": "Benford_Amount", "rows": "9", "derived": True, "active": False},
            {"name": "SoD_Conflicts", "rows": "23", "derived": True, "active": False},
            {"name": "Vendor_Master", "rows": "412", "derived": False, "active": False},
            {"name": "User_Access_List", "rows": "58", "derived": False, "active": False},
        ])
        amt = df["Amount"] if "Amount" in df.columns else None
        if amt is not None:
            self._selection = f"Amount · Sum {amt.sum():,.2f} · Avg {amt.mean():,.2f} · Min {amt.min():,.2f} · Max {amt.max():,.2f}"
        self.datasetChanged.emit()

    @staticmethod
    def _describe_step(op: str, p: dict) -> str:
        """Plain-language summary of a step for the Applied Steps list."""
        if op == "split_columns_by_delimiter":
            d = p.get("custom_delimiter") if p.get("delimiter") == "custom" else p.get("delimiter")
            where = "first" if p.get("max_splits") == 1 else "every"
            return f"{p.get('column')} at “{d}” · {where} delimiter"
        if op == "rename_columns":
            return ", ".join(f"{r['old_name']} → {r['new_name']}" for r in p.get("renames", []))
        return ", ".join(f"{k}: {v}" for k, v in p.items() if v not in (None, "", -1, [], {}))

    @Property("QVariantList", notify=datasetChanged)
    def highlightedColumns(self):
        cols = list(self.grid.frame.columns)
        return [cols.index(c) for c in self._highlight if c in cols]

    @Property("QVariantList", notify=datasetChanged)
    def columnProfiles(self):
        return column_profiles(self.grid.frame, self._highlight)

    @Property("QVariantList", notify=sqlChanged)
    def sqlColumnProfiles(self):
        return column_profiles(self.sqlResult.frame) if self.sqlResult.frame.width else []

    @Property(str, notify=datasetChanged)
    def datasetName(self):
        return "GL_Journal_FY2026"

    @Property(int, notify=datasetChanged)
    def rowCount(self):
        return self.grid.frame.height

    @Property(int, notify=datasetChanged)
    def columnCount(self):
        return self.grid.frame.width

    @Property(int, notify=datasetChanged)
    def stepCount(self):
        return len(self._pipeline.steps)

    @Property(str, notify=datasetChanged)
    def flagSummary(self):
        df = self.grid.frame
        sod = int((df["Posted_By"] == df["Approved_By"]).sum()) if {"Posted_By", "Approved_By"} <= set(df.columns) else 0
        near = int(df["Amount"].is_between(4_500_000, 4_999_999.99).sum()) if "Amount" in df.columns else 0
        return f"SoD {sod} · Near limit {near}"

    @Property(str, notify=datasetChanged)
    def selectionSummary(self):
        return self._selection

    @Property("QVariantList", notify=datasetChanged)
    def columnNames(self):
        return list(self.grid.frame.columns)

    @Property("QVariantList", notify=datasetChanged)
    def amountHistogram(self):
        df = self.grid.frame
        if "Amount" not in df.columns:
            return []
        vals = df["Amount"].abs().drop_nulls()
        vals = vals.filter(vals > 0).log10()
        lo, hi = float(vals.min()), float(vals.max())
        bins = [0] * 18
        for v in vals.to_list():
            bins[min(17, int((v - lo) / (hi - lo + 1e-9) * 18))] += 1
        top = max(bins) or 1
        return [b / top for b in bins]

    @Property("QVariantList", notify=datasetChanged)
    def amountStats(self):
        a = self.grid.frame["Amount"]
        return [{"k": "Min", "v": f"{a.min():,.0f}"}, {"k": "Median", "v": f"{a.median():,.0f}"},
                {"k": "Max", "v": f"{a.max() / 1e6:,.2f}m"}, {"k": "Mean", "v": f"{a.mean():,.0f}"},
                {"k": "Negative", "v": f"{int((a < 0).sum()):,}"}, {"k": "Empty", "v": f"{a.null_count():,}"}]

    # ------------------------------------------------------------ split column
    _DELIMS = {"Space": " ", "Comma": ",", "Tab": "\t", "Pipe": "|", "Semicolon": ";", "Dash": "-"}

    def _delimiter(self, choice: str, custom: str) -> str:
        return custom if choice == "Custom" else self._DELIMS.get(choice, " ")

    @Slot(str, str, str, int)
    def previewSplit(self, column: str, choice: str, custom: str, max_splits: int):
        """Live preview of the engine's split: first rows before/after, plus counts
        over the whole dataset."""
        df = self.grid.frame
        if column not in df.columns:
            return
        delim = self._delimiter(choice, custom)
        series = df[column].cast(pl.Utf8)
        has = series.str.contains(delim, literal=True).fill_null(False) if delim else series.is_null()
        self._preview_stats = {"split": int(has.sum()), "unsplit": int(df.height - has.sum())}
        items = []
        for v in series.head(9).to_list():
            v = v or ""
            if delim and delim in v:
                a, b = v.split(delim, 1) if max_splits == 1 else (v.split(delim)[0], delim.join(v.split(delim)[1:]))
                items.append({"before": v, "parts": [a, delim, b], "after1": a, "after2": b, "split": True})
            else:
                items.append({"before": v, "parts": [v, "", ""], "after1": v, "after2": "", "split": False})
        self.preview.set_items(items)
        self.previewChanged.emit()

    @Property(int, notify=previewChanged)
    def previewSplitCount(self):
        return self._preview_stats["split"]

    @Property(int, notify=previewChanged)
    def previewUnsplitCount(self):
        return self._preview_stats["unsplit"]

    @Slot(str, str, str, int, str, str)
    def applySplit(self, column: str, choice: str, custom: str, max_splits: int, name1: str, name2: str):
        """Runs the real engine operation as a pipeline step, then renames its
        output columns to the names chosen in the dialog."""
        try:
            delim = self._delimiter(choice, custom)
            params = {"column": column, "delimiter": "custom", "custom_delimiter": delim, "max_splits": max_splits}
            before = set(self._pipeline.apply().columns)
            created = self._pipeline.add_step("split_columns_by_delimiter", params)
            created = [c for c in self._pipeline.apply().columns if c not in before]
            rename = {}
            for old, new in zip(created, [name1, name2]):
                if new and new != old:
                    rename[old] = new
            if rename:
                self._pipeline.add_step("rename_columns", {
                    "renames": [{"old_name": o, "new_name": n} for o, n in rename.items()]})
            new_cols = [rename.get(c, c) for c in created]
            self._refresh(highlight=new_cols)
            self.toast.emit(f"Split {column} into {len(new_cols)} columns · step {len(self._pipeline.steps)}", "success")
        except Exception as e:  # surfaced to the user, not swallowed
            self.toast.emit(f"Split failed: {e}", "error")

    @Slot()
    def undoStep(self):
        if self._pipeline.steps:
            self._pipeline.steps.pop()
            self._pipeline._cache = {0: self._pipeline.original_df}
            self._refresh()
            self.toast.emit("Last step undone", "info")

    # ------------------------------------------------------------ SQL
    @Slot(str)
    def runSql(self, query: str):
        from services.sql_query_service import SQLQueryService
        svc = SQLQueryService()
        svc.register_dataframe("gl_journal_fy2026", self.grid.frame)
        params = self._pipeline.parameters

        def literal(m):
            v = params.get(m.group(1))
            if v is None:
                raise ValueError(f"Unknown parameter {{{{{m.group(1)}}}}}")
            return repr(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'"

        t0 = time.perf_counter()
        try:
            sql = re.sub(r"\{\{\s*(\w+)\s*\}\}", literal, query)
            result = svc.execute_query(sql)
            ms = (time.perf_counter() - t0) * 1000
            self.sqlResult.set_frame(result)
            self.sqlProfiles.set_items(column_profiles(result))
            self._sql_info = f"{result.height:,} rows · {ms:,.0f} ms · DuckDB"
            self._sql_error = ""
        except Exception as e:
            self._sql_error = str(e)
            self._sql_info = ""
        self.sqlChanged.emit()

    @Property(str, notify=sqlChanged)
    def sqlInfo(self):
        return self._sql_info

    @Property(str, notify=sqlChanged)
    def sqlError(self):
        return self._sql_error

    @Property(int, notify=sqlChanged)
    def sqlRowCount(self):
        return self.sqlResult.frame.height

    @Property("QVariantList", constant=True)
    def parameters(self):
        return [{"k": k, "v": f"{v:,}" if isinstance(v, (int, float)) else str(v)}
                for k, v in self._pipeline.parameters.items()] + [{"k": "period_end", "v": "2026-12-31"}]

    @Property("QVariantList", notify=datasetChanged)
    def schemaColumns(self):
        return [{"name": c, "type": str(t).split("(")[0].upper().replace("UTF8", "VARCHAR").replace("STRING", "VARCHAR")}
                for c, t in self.grid.frame.schema.items()]

    @Slot(QObject)
    def attachSqlHighlighter(self, quick_document):
        if isinstance(quick_document, QQuickTextDocument):
            self._highlighters.append(SqlHighlighter(quick_document.textDocument(), self._colors()))

    @Slot()
    def refreshHighlighters(self):
        for h in self._highlighters:
            h.set_colors(self._colors())
