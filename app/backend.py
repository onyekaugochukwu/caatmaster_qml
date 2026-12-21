"""Backend object exposed to QML as ``backend``: the bridge between the QML
screens and the CaatMaster engine (core/, services/).

It owns the open Project, the active Dataset and that dataset's
TransformationPipeline, and exposes them to QML as list models and
properties. Every data operation goes through the engine; nothing here
re-implements engine logic.
"""
from __future__ import annotations

import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import polars as pl
from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQuick import QQuickTextDocument

from .viz import VizMixin
from .models import DictListModel, PolarsTableModel, column_profiles, numeric_kind
from .sql_highlighter import SqlHighlighter


def sample_journal(n: int = 2000, seed: int = 7) -> pl.DataFrame:
    """A realistic GL journal for the sample project (fictional company)."""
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


def sample_vendors(seed: int = 11) -> pl.DataFrame:
    rng = random.Random(seed)
    names = ["Apex Logistics", "Bluewater Foods", "Crestline Media", "Delta Paper", "Eko Facilities",
             "Fidelity Couriers", "Greenfield Agro", "Harbor IT", "Ivory Prints", "Jade Consulting"]
    rows = [(f"V{1000 + i}", n, rng.choice(["Lagos", "Abuja", "Port Harcourt", "Ibadan"]),
             f"0{rng.randint(100000000, 999999999)}", rng.choice(["Active", "Active", "Active", "Blocked"]))
            for i, n in enumerate(names * 4)]
    return pl.DataFrame(rows, schema=["Vendor_ID", "Vendor_Name", "City", "Bank_Account", "Status"], orient="row")


def sql_name(name: str) -> str:
    """Dataset name → SQL table name, exactly as the engine registers it."""
    from caatmaster.services.sql_query_service import sanitize_table_name
    return sanitize_table_name(name)


def _fmt_value(v) -> str:
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, (int, float)):
        return f"{v:,}"
    return str(v)


class Backend(VizMixin):
    projectChanged = Signal()
    datasetChanged = Signal()
    previewChanged = Signal()
    sqlChanged = Signal()
    recentChanged = Signal()
    inspectChanged = Signal()
    busyChanged = Signal()
    findingChanged = Signal()
    importInfoChanged = Signal()
    reportRequested = Signal(int)
    toast = Signal(str, str)  # message, kind

    def __init__(self, theme_colors_getter, parent=None):
        super().__init__(parent)
        from caatmaster.core.data_processor import TransformationPipeline
        from caatmaster.core.operation_registry import OPERATION_REGISTRY

        self._registry = OPERATION_REGISTRY
        self._Pipeline = TransformationPipeline
        self._colors = theme_colors_getter
        self._highlighters: List[SqlHighlighter] = []

        self.grid = PolarsTableModel(parent=self)
        self.profiles = DictListModel(["name", "badge", "kind", "valid", "note", "warn", "isNew"], self)
        self.steps = DictListModel(["n", "title", "detail", "latest", "on", "op", "isSource", "rows", "rowNote", "rowLevel"], self)
        self.datasets = DictListModel(["id", "name", "rows", "derived", "active", "depth", "kind", "stale"], self)
        self.preview = DictListModel(["before", "parts", "after1", "after2", "split"], self)
        self.sqlResult = PolarsTableModel(parent=self)
        self.sqlProfiles = DictListModel(["name", "badge", "kind", "valid", "note", "warn", "isNew"], self)
        self.findingGrid = PolarsTableModel(parent=self)
        # Inspect-before-load import: the last inspected file and its preview.
        self.importPreview = PolarsTableModel(parent=self)
        self._pending_import = None
        self._import_info: Dict[str, Any] = {}
        self._finding_profiles: List[Dict[str, Any]] = []

        self.project = None
        self.project_path: Optional[str] = None
        self.dataset = None
        self._dirty = False
        self._frame = pl.DataFrame()
        self._preview_stats = {"split": 0, "unsplit": 0}
        self._sql_info = ""
        self._sql_error = ""
        self._highlight: List[str] = []
        self._inspect_col = ""
        self._busy = ""
        self._init_ops()
        self._init_ai()
        self._init_viz()

    # ================================================================ project
    @property
    def pipeline(self):
        return self.dataset.transformation_pipeline if self.dataset else None

    def _set_project(self, project, path: Optional[str]):
        self.project = project
        self.project_path = path
        self._dirty = False
        for ds in project.list_datasets():
            if ds.transformation_pipeline is None and ds.original_dataframe is not None:
                ds.set_pipeline(self._Pipeline(ds.original_dataframe))
            if ds.transformation_pipeline is not None:
                ds.transformation_pipeline.set_parameters(project.parameters)
        active = getattr(project, "last_active_dataset_id", None) or project.metadata.get("last_active_dataset_id")
        first = project.get_dataset(active) if active else None
        if first is None and project.datasets:
            first = project.list_datasets()[0]
        self.dataset = first
        self._attach_ai()
        self.projectChanged.emit()
        self._refresh()

    def _mark_dirty(self):
        if not self._dirty:
            self._dirty = True
            self.projectChanged.emit()

    @Property(bool, notify=projectChanged)
    def hasProject(self):
        return self.project is not None

    @Property(str, notify=projectChanged)
    def projectName(self):
        return self.project.name if self.project else ""

    @Property(str, notify=projectChanged)
    def clientName(self):
        return (self.project.client_name or "") if self.project else ""

    @Property(str, notify=projectChanged)
    def projectPath(self):
        return self.project_path or ""

    @Property(bool, notify=projectChanged)
    def dirty(self):
        return self._dirty

    @Property("QVariantMap", notify=projectChanged)
    def projectInfo(self):
        p = self.project
        if not p:
            return {}
        return {"name": p.name, "client": p.client_name or "", "phase": p.phase or "",
                "type": p.engagement_type or "", "risk": p.risk_score or 0,
                "description": p.description or "", "datasets": len(p.datasets),
                "created": str(p.metadata.get("created_at", ""))[:10],
                "modified": str(p.metadata.get("last_modified", ""))[:16].replace("T", " ")}

    @Property("QVariantList", notify=recentChanged)
    def recentProjects(self):
        from caatmaster.core.recent_projects import list_recent
        out = []
        for e in list_recent():
            when = e.get("last_opened", "")
            try:
                when = datetime.fromisoformat(when).strftime("%d %b %Y, %H:%M")
            except ValueError:
                pass
            out.append({"name": e.get("name", Path(e["path"]).stem), "path": e["path"],
                        "folder": str(Path(e["path"]).parent), "when": when, "pinned": bool(e.get("pinned"))})
        return out

    @Slot(str, str, str, str)
    def newProject(self, name: str, client: str, engagement: str, phase: str):
        from caatmaster.core.project_manager import Project
        p = Project(name=name.strip() or "Untitled project", client_name=client.strip() or None,
                    engagement_type=engagement or "financial audit", phase=(phase or "planning").lower())
        self._set_project(p, None)
        self._dirty = True
        self.projectChanged.emit()
        self.toast.emit(f"Created {p.name}. Import a dataset to start", "success")

    @Slot()
    def openSampleProject(self):
        from caatmaster.core.project_manager import Dataset, Project
        p = Project(name="FY2026 GL Audit", client_name="Acme Foods Plc", phase="fieldwork",
                    engagement_type="financial audit", risk_score=6)
        p.parameters = {"sod_threshold": 1_000_000, "materiality": 25_000_000, "period_end": "2026-12-31"}
        for name, df in (("GL_Journal_FY2026", sample_journal()), ("Vendor_Master", sample_vendors())):
            ds = Dataset(name=name, dataframe=df)
            ds.set_pipeline(self._Pipeline(df))
            p.add_dataset(ds)
        self._set_project(p, None)

    @Slot(str)
    def openProject(self, path: str):
        path = self._local(path)
        try:
            from caatmaster.core.caat_format import is_caat_file, load_caat
            from caatmaster.core.project_manager import ProjectExporter
            from caatmaster.core.recent_projects import add_recent
            from caatmaster.core.session_state import set_active_project
            self._set_busy("Opening project…")
            if is_caat_file(path):
                project = load_caat(path)
                add_recent(path, project.name)
                set_active_project(path)
                self._set_project(project, path)
            else:
                self._set_project(ProjectExporter.import_project(path), None)
            self.recentChanged.emit()
            self.toast.emit(f"Opened {self.project.name}", "success")
        except Exception as e:
            self.toast.emit(f"Couldn't open project: {e}", "error")
        finally:
            self._set_busy("")

    @Slot(result=bool)
    def saveProject(self):
        """Save to the current path; returns False when a path is needed."""
        if not self.project:
            return True
        if not self.project_path:
            return False
        return self._save_to(self.project_path)

    @Slot(str)
    def exportWorkflow(self, path: str):
        """The project's recipe without its data, for `caatmaster run`."""
        from caatmaster.core.caat_format import save_workflow
        if not self.project:
            return
        path = self._local(path)
        if not path.lower().endswith(".caatflow"):
            path += ".caatflow"
        try:
            save_workflow(self.project, path, author="CaatMaster app")
            self.toast.emit(f"Workflow saved: {Path(path).name}. Run it with: caatmaster run {Path(path).name}", "success")
        except Exception as e:
            self.toast.emit(f"Workflow not saved: {e}", "error")

    @Slot(str)
    def saveProjectAs(self, path: str):
        path = self._local(path)
        if not path.lower().endswith(".caat"):
            path += ".caat"
        self._save_to(path)

    def _save_to(self, path: str) -> bool:
        from caatmaster.core.caat_format import save_caat
        from caatmaster.core.recent_projects import add_recent
        from caatmaster.core.session_state import set_active_project
        try:
            # Saving records this session's findings in the register (first
            # and last seen, counts), as a headless run does.
            from . import reports
            from caatmaster.core import findings_register as fr
            fr.sync(self.project, reports.findings(self.project, self.dataset.id if self.dataset else "", self._frame),
                    run_label="app")
            save_caat(self.project, path, active_dataset_id=self.dataset.id if self.dataset else None)
            self.project_path = path
            self._dirty = False
            add_recent(path, self.project.name)
            set_active_project(path)
            self.projectChanged.emit()
            self.recentChanged.emit()
            self.toast.emit(f"Saved {Path(path).name}", "success")
            return True
        except Exception as e:
            self.toast.emit(f"Couldn't save: {e}", "error")
            return False

    @Slot(str)
    def togglePinRecent(self, path: str):
        from caatmaster.core.recent_projects import toggle_pin
        toggle_pin(path)
        self.recentChanged.emit()

    @Slot(str)
    def removeRecent(self, path: str):
        from caatmaster.core.recent_projects import remove_recent
        remove_recent(path)
        self.recentChanged.emit()

    @Slot()
    def closeProject(self):
        self.project = None
        self.project_path = None
        self.dataset = None
        self._dirty = False
        self.projectChanged.emit()
        self._refresh()

    @Slot(str, "QVariant")
    def setParameter(self, key: str, value):
        if not self.project or not key.strip():
            return
        self.project.parameters[key.strip()] = value
        for ds in self.project.list_datasets():
            if ds.transformation_pipeline:
                ds.transformation_pipeline.set_parameters(self.project.parameters)
        self._mark_dirty()
        self._refresh(self._highlight)

    # ---------------------------------------------------------- IFRS mapping
    @Slot(str, str, str, "QVariantList", result="QVariantList")
    def ifrsSuggest(self, account_col: str, name_col: str, balance_col: str, current_rows):
        """Rows for the IFRS mapping table: lines already filled in keep
        their line item; the rest get the rule-based suggestion, with its
        reason and confidence. Deterministic - keyword rules only."""
        from caatmaster.core.ifrs_statements import suggest_mapping
        if account_col not in self._frame.columns:
            return []
        kept = {str(r.get("account")): r.get("line_item") for r in (current_rows or [])
                if r.get("account") and r.get("line_item")}
        rows = suggest_mapping(self._frame, account_col, name_col if name_col in self._frame.columns else None,
                               balance_col if balance_col in self._frame.columns else None, approved=kept)
        for r in rows:
            if r["confidence"] == "approved":
                r["confidence"], r["reason"] = "kept", "as entered"
            r["note"] = f"{r['confidence']} · {r['reason']}"
            r.pop("balance", None)
        return rows

    # ------------------------------------------------------------ materiality
    @Property("QVariantList", constant=True)
    def materialityBenchmarks(self):
        from caatmaster.services.analytical_procedures import BENCHMARKS
        return [{"key": k, "label": b["label"], "default": b["default"],
                 "range": f"{b['range'][0]:g}–{b['range'][1]:g}%"} for k, b in BENCHMARKS.items()]

    @Slot(result="QVariantMap")
    def materialityInputs(self):
        """The benchmark and percentages last saved, to reopen the dialog with."""
        return dict((self.project.metadata.get("materiality_inputs") or {}) if self.project else {})

    @Slot(str, result="QVariant")
    def columnTotal(self, column: str):
        """Sum of a numeric column of the current dataset (for a benchmark)."""
        import polars as pl
        if column not in self._frame.columns:
            return None
        v = self._frame[column].cast(pl.Float64, strict=False).sum()
        return None if v is None else float(v)

    @Slot(str, "QVariant", "QVariant", "QVariant", "QVariant", "QVariant", result="QVariantMap")
    def materialityPreview(self, benchmark, amount, pct, perf_pct, trivial_pct, rounding):
        from caatmaster.services.analytical_procedures import compute_materiality
        num = lambda v, d=None: d if v in (None, "") else float(str(v).replace(",", ""))
        try:
            return compute_materiality(benchmark, num(amount), num(pct), num(perf_pct, 75.0),
                                       num(trivial_pct, 5.0), num(rounding, 0.0))
        except (ValueError, TypeError) as e:
            return {"error": str(e)}

    @Slot(str, "QVariant", "QVariant", "QVariant", "QVariant", "QVariant", result=str)
    def applyMateriality(self, benchmark, amount, pct, perf_pct, trivial_pct, rounding):
        """Store materiality, performance_materiality, clearly_trivial and
        materiality_basis as project parameters. Returns "" or the error."""
        if not self.project:
            return "Open a project first"
        r = self.materialityPreview(benchmark, amount, pct, perf_pct, trivial_pct, rounding)
        if "error" in r:
            return r["error"]
        for k in ("materiality", "performance_materiality", "clearly_trivial"):
            self.project.parameters[k] = r[k]
        self.project.parameters["materiality_basis"] = r["basis"] + ("; " + "; ".join(r["notes"]) if r["notes"] else "")
        self.project.metadata["materiality_inputs"] = {"benchmark": benchmark, "amount": str(amount or ""), "pct": str(pct or ""),
                                                       "perf_pct": str(perf_pct or ""), "trivial_pct": str(trivial_pct or ""),
                                                       "rounding": str(rounding or "")}
        for ds in self.project.list_datasets():
            if ds.transformation_pipeline:
                ds.transformation_pipeline.set_parameters(self.project.parameters)
        self._mark_dirty()
        self._refresh(self._highlight)
        return ""

    @Slot(str)
    def removeParameter(self, key: str):
        if self.project and key in self.project.parameters:
            del self.project.parameters[key]
            self._mark_dirty()
            self._refresh(self._highlight)

    # ================================================================ import
    @staticmethod
    def _local(path: str) -> str:
        return QUrl(path).toLocalFile() if path.startswith("file:") else path

    @Slot(str, result="QVariantList")
    def excelSheets(self, path: str):
        path = self._local(path)
        if not path.lower().endswith((".xlsx", ".xls", ".xlsm")):
            return []
        try:
            from caatmaster.core.data_processor import LegacyDataProcessor
            return LegacyDataProcessor().get_excel_sheets(path)
        except Exception as e:
            self.toast.emit(f"Couldn't read the workbook's sheets: {e}", "error")
            return []

    @Slot(str, str, str)
    def importFile(self, path: str, sheet: str, name: str):
        """Inspect and import in one go: loads only if every record loads."""
        info = self.inspectImport(path, sheet, "", "", "auto")
        if info.get("error"):
            self.toast.emit(f"Import failed: {info['error']}", "error")
            return
        self.importInspected(name, False)

    @Slot(str, str, str, str, str, result="QVariantMap")
    def inspectImport(self, path: str, sheet: str, encoding: str, delimiter: str, header: str):
        """Read a file with full accounting without adding it to the project.
        header: "auto" | "yes" | "no". Fills importInfo and importPreviewModel."""
        from caatmaster.core.safe_import import safe_read, SafeImportError, DELIMITER_NAMES
        path = self._local(path)
        opts: Dict[str, Any] = {}
        if encoding:
            opts["encoding"] = encoding
        if delimiter:
            opts["delimiter"] = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}.get(delimiter, delimiter)
        if header in ("yes", "no"):
            opts["has_header"] = header == "yes"
        ext = Path(path).suffix.lower()
        if ext not in (".csv", ".tsv", ".txt", ".dat"):
            opts = {}
        self._pending_import = None
        try:
            self._set_busy(f"Checking {Path(path).name}…")
            result = safe_read(path, sheet or None, **opts)
        except SafeImportError as e:
            result = e.result
            info = {"error": str(e), "path": path, "sheet": sheet}
            if result is None:
                self._import_info = info
                self.importPreview.set_frame(pl.DataFrame())
                self.importInfoChanged.emit()
                return info
        except Exception as e:
            info = {"error": f"{type(e).__name__}: {e}", "path": path, "sheet": sheet}
            self._import_info = info
            self.importPreview.set_frame(pl.DataFrame())
            self.importInfoChanged.emit()
            return info
        finally:
            self._set_busy("")
        r = result.report
        self._pending_import = (path, sheet or None, result)
        info = {
            "error": "", "path": path, "sheet": sheet, "statement": r.statement(),
            "records": r.records_in_file, "loaded": r.rows_loaded, "rejected": r.rows_rejected,
            "blank": r.blank_lines, "multiline": r.multiline_records, "reconciles": r.reconciles,
            "passes": result.passes(), "kind": r.file_kind,
            "encoding": {"utf-8": "UTF-8", "utf-8-sig": "UTF-8 (BOM)", "cp1252": "Windows-1252",
                         "utf-16-le": "UTF-16", "utf-16-be": "UTF-16", "latin-1": "Latin-1"}.get(r.encoding or "", r.encoding or ""),
            "delimiter": DELIMITER_NAMES.get(r.delimiter or "", r.delimiter or ""),
            "lineEnding": r.line_ending or "", "header": r.has_header,
            "warnings": list(r.warnings),
            "columns": [{"name": k, "type": v.get("type") or "", "note": v.get("note") or ""} for k, v in r.columns.items()],
            "rejects": [{"line": x["line"], "reason": x["reason"], "raw": (x["raw"] or "")[:300]}
                        for x in result.rejects.head(500).to_dicts()],
            "contract": list(r.contract_checks),
        }
        self._import_info = info
        self.importPreview.set_frame(result.frame.head(200))
        self._import_profiles = column_profiles(result.frame.head(200)) if result.frame.width else []
        self.importInfoChanged.emit()
        return info

    @Property("QVariantMap", notify=importInfoChanged)
    def importInfo(self):
        return self._import_info

    @Property("QVariantList", notify=importInfoChanged)
    def importProfiles(self):
        return getattr(self, "_import_profiles", [])

    @Slot(str, bool, result=bool)
    def importInspected(self, name: str, accept_rejects: bool) -> bool:
        """Add the last inspected file as a dataset. A file with rejected
        rows loads only when the auditor accepts them; they stay with the
        dataset (quarantined) and are listed as a finding."""
        from caatmaster.core.project_manager import Dataset, file_fingerprint
        if not self._pending_import:
            self.toast.emit("Choose a file to import first", "info")
            return False
        path, sheet, result = self._pending_import
        r = result.report
        if not r.reconciles:
            self.toast.emit("Import stopped: the record counts don't reconcile", "error")
            return False
        if r.rows_rejected and not accept_rejects:
            self.toast.emit(f"Not imported: {r.rows_rejected:,} rows could not be loaded. Review them, then "
                            f"import with them set aside.", "error")
            return False
        if not self.project:
            self.newProject("Untitled project", "", "", "")
        df = result.frame
        base = name.strip() or (Path(path).stem + (f"_{sheet}" if sheet else ""))
        ds = Dataset(name=self._unique_name(base), dataframe=df, source_file_path=path, source_sheet_name=sheet)
        ds.fingerprint = file_fingerprint(path, df, sheet)
        rep = r.to_dict()
        if r.rows_rejected:
            import getpass
            from datetime import datetime
            rep["rejects_accepted"] = {"by": getpass.getuser(), "at": datetime.now().isoformat(timespec="seconds")}
        ds.import_report = rep
        ds.rejected_rows = result.rejects if result.rejects.height else None
        ds.set_pipeline(self._Pipeline(df))
        ds.transformation_pipeline.set_parameters(self.project.parameters)
        self.project.add_dataset(ds)
        self.dataset = ds
        self._pending_import = None
        self._attach_ai()
        self._mark_dirty()
        self._refresh()
        msg = f"Imported {ds.name} · {r.statement()}"
        self.toast.emit(msg, "warning" if r.rows_rejected else "success")
        return True

    def _unique_name(self, base: str) -> str:
        names = {d.name for d in self.project.list_datasets()} if self.project else set()
        name, i = base, 2
        while name in names:
            name, i = f"{base}_{i}", i + 1
        return name

    def add_derived_dataset(self, name: str, df: pl.DataFrame, sources: List[str], op: str,
                            params: Optional[Dict[str, Any]] = None, output: Optional[str] = None):
        """Used by operations that produce a new dataset (summaries, joins, tests).
        `params` (and `output`, for operations that make several datasets) are
        the recipe that lets the dataset be rebuilt from its parents; without
        them it is kept as a snapshot."""
        from caatmaster.core.project_manager import Dataset
        ds = Dataset(name=self._unique_name(name), dataframe=df, source_dataset_ids=sources, source_operation=op,
                     source_params=params, source_output=output)
        from caatmaster.core.dataset_graph import mark_built
        mark_built(self.project, ds)
        ds.set_pipeline(self._Pipeline(df))
        ds.transformation_pipeline.set_parameters(self.project.parameters)
        self.project.add_dataset(ds)
        self.dataset = ds
        self._attach_ai()
        self._mark_dirty()
        self._refresh()
        return ds

    # ================================================================ datasets
    @Slot(str)
    def selectDataset(self, ds_id: str):
        if self.project and ds_id in self.project.datasets and (not self.dataset or self.dataset.id != ds_id):
            self.dataset = self.project.datasets[ds_id]
            self.project.metadata["last_active_dataset_id"] = ds_id
            self._inspect_col = ""
            self._refresh()

    @Slot(str, str)
    def renameDataset(self, ds_id: str, name: str):
        if self.project and ds_id in self.project.datasets and name.strip():
            self.project.datasets[ds_id].name = self._unique_name(name.strip())
            self._mark_dirty()
            self._refresh(self._highlight)

    @Slot(str)
    def duplicateDataset(self, ds_id: str):
        if self.project and ds_id in self.project.datasets:
            src = self.project.datasets[ds_id]
            self.add_derived_dataset(src.name + "_copy", src.get_current_dataframe(), [ds_id], "duplicate", {})

    @Slot(str)
    def deleteDataset(self, ds_id: str):
        if self.project and ds_id in self.project.datasets:
            name = self.project.datasets[ds_id].name
            kids = [d for d in self.project.list_datasets() if ds_id in (d.source_dataset_ids or [])]
            for k in kids:
                if k.recipe_kind() == "derived":
                    k.set_recipe_kind("snapshot")
            self.project.remove_dataset(ds_id)
            if kids:
                self.toast.emit(f"{len(kids)} dataset{'s' if len(kids) != 1 else ''} made from {name} "
                                f"{'are' if len(kids) != 1 else 'is'} now kept as {'snapshots' if len(kids) != 1 else 'a snapshot'}", "info")
            if self.dataset and self.dataset.id == ds_id:
                rest = self.project.list_datasets()
                self.dataset = rest[0] if rest else None
            self._mark_dirty()
            self._refresh()
            self.toast.emit(f"Removed {name}", "info")

    @Slot()
    def refreshFromSource(self):
        """Input: re-read its file. Derived: rebuild it from its parents.
        Either way everything made from it is rebuilt too, all or nothing."""
        if not self.dataset:
            return
        d = self.dataset
        if d.recipe_kind() == "input" and not d.can_refresh():
            self.toast.emit("This dataset has no source file to refresh from", "info")
            return
        if d.recipe_kind() == "snapshot":
            self.toast.emit(f"{d.name} is kept as a snapshot. Rebuild it from its parents to refresh it.", "info")
            return
        self._run_refresh([d.id], reread=True)

    @Slot()
    def refreshAll(self):
        """Re-read every source file and rebuild every derived dataset."""
        if self.project:
            self._run_refresh(None, reread=True)

    @Slot()
    def updateStale(self):
        """Rebuild every dataset built from an older version of its parents."""
        from caatmaster.core.dataset_graph import stale_datasets
        if not self.project:
            return
        ids = [d.id for d in stale_datasets(self.project)]
        if not ids:
            self.toast.emit("Everything is up to date", "info")
            return
        self._run_refresh(ids, reread=False)

    @Slot(str)
    def rebuildDataset(self, ds_id: str):
        """Rebuild one derived dataset (and any stale datasets it's made
        from) from its parents' current output, then everything after it."""
        from caatmaster.core.dataset_graph import ancestors, stale_datasets
        if not self.project or ds_id not in self.project.datasets:
            return
        stale = {d.id for d in stale_datasets(self.project)}
        ids = [ds_id] + [a for a in ancestors(self.project, [ds_id]) if a in stale]
        self._run_refresh(ids, reread=False)

    @Slot(str, bool)
    def setSnapshot(self, ds_id: str, frozen: bool):
        if not self.project or ds_id not in self.project.datasets:
            return
        d = self.project.datasets[ds_id]
        if frozen:
            d.set_recipe_kind("snapshot")
            self.toast.emit(f"{d.name} is kept as it is: refreshes won't change it", "info")
        else:
            d.set_recipe_kind(None)
            if d.recipe_kind() != "derived":
                self.toast.emit(f"{d.name} can't be rebuilt: how it was made wasn't recorded", "info")
                return
            self.toast.emit(f"{d.name} will be rebuilt from its parents on refresh", "info")
        self._mark_dirty()
        self._refresh(self._highlight)

    def _run_refresh(self, ids, reread: bool):
        from caatmaster.core.dataset_graph import refresh
        try:
            self._set_busy("Refreshing…")
            result = refresh(self.project, ids, reread=reread,
                             ai_manager=getattr(self.pipeline, "ai_manager", None) if self.pipeline else None)
        finally:
            self._set_busy("")
        if result.ok:
            self._mark_dirty()
            self._refresh(self._highlight)
            self.toast.emit(result.summary(), "success")
        else:
            self.datasetChanged.emit()
            self.toast.emit(result.summary(), "error")
        return result.ok

    def _dataset_tree(self) -> List[Dict[str, Any]]:
        if not self.project:
            return []
        all_ds = self.project.list_datasets()
        ids = {d.id for d in all_ds}
        children: Dict[Optional[str], list] = {}
        for d in all_ds:
            parent = next((s for s in d.source_dataset_ids if s in ids), None)
            children.setdefault(parent, []).append(d)
        out: List[Dict[str, Any]] = []
        from caatmaster.core.dataset_graph import stale_datasets
        try:
            stale = {d.id for d in stale_datasets(self.project)}
        except Exception:
            stale = set()

        def walk(parent, depth):
            for d in children.get(parent, []):
                df = d.original_dataframe if d.transformation_pipeline is None else None
                rows = (df.height if df is not None else self._safe_rows(d))
                out.append({"id": d.id, "name": d.name, "rows": f"{rows:,}", "derived": depth > 0,
                            "active": bool(self.dataset and d.id == self.dataset.id), "depth": depth,
                            "kind": d.recipe_kind(), "stale": d.id in stale})
                walk(d.id, depth + 1)
        walk(None, 0)
        return out

    @staticmethod
    def _safe_rows(d) -> int:
        try:
            return d.get_current_dataframe().height
        except Exception:
            return d.original_dataframe.height if d.original_dataframe is not None else 0

    # ================================================================ refresh
    def _set_busy(self, text: str):
        self._busy = text
        self.busyChanged.emit()

    @Property(str, notify=busyChanged)
    def busy(self):
        return self._busy

    def _refresh(self, highlight: List[str] = None):
        self._highlight = list(highlight or [])
        error = ""
        if self.pipeline is not None:
            try:
                df = self.pipeline.apply()
            except Exception as e:  # a step failed: show the data up to the last good step
                error = str(e)
                df = self._last_good_frame()
        else:
            df = pl.DataFrame()
        self._frame = df
        self.grid.set_frame(df, highlight)
        self.profiles.set_items(column_profiles(df, highlight) if df.width else [])
        self.steps.set_items(self._step_items())
        self.datasets.set_items(self._dataset_tree())
        if self._inspect_col not in df.columns:
            self._inspect_col = next((c for c, t in df.schema.items() if t.is_numeric()),
                                     df.columns[0] if df.width else "")
        self.datasetChanged.emit()
        self.inspectChanged.emit()
        if error:
            self.toast.emit(f"A step failed: {error}", "error")

    def _last_good_frame(self) -> pl.DataFrame:
        p = self.pipeline
        for i in range(len(p.steps) - 1, -1, -1):
            try:
                return p.apply(i)
            except Exception:
                continue
        return p.original_df

    def _step_items(self) -> List[Dict[str, Any]]:
        if not self.dataset:
            return []
        d = self.dataset
        if d.source_file_path:
            src = Path(d.source_file_path).name + (f" › {d.source_sheet_name}" if d.source_sheet_name else "")
        elif d.source_operation:
            parents = [self.project.datasets[s].name for s in d.source_dataset_ids if s in self.project.datasets]
            src = f"{d.source_operation.replace('_', ' ')} of {', '.join(parents) or 'another dataset'}"
        else:
            src = "Created in CaatMaster"
        from caatmaster.core.data_processor import row_change_note
        from caatmaster.services.report_data import completeness
        base = self.pipeline.original_df.height if self.pipeline else 0
        comp = completeness(d)
        items = [{"n": 0, "title": "Source", "detail": f"{src} · {base:,} rows", "latest": False,
                  "on": True, "op": "", "isSource": True, "rows": comp, "rowNote": "",
                  "rowLevel": "warning" if d.rejected_rows is not None and d.rejected_rows.height else ""}]
        for i, s in enumerate(self.pipeline.steps if self.pipeline else []):
            label = self._registry.get(s.operation_id, {}).get("display_name", s.operation_id)
            note = row_change_note(s)
            if s.rows_in is None or s.rows_out is None:
                rows = ""
            elif s.rows_in == s.rows_out:
                rows = f"{s.rows_out:,} rows"
            else:
                rows = f"{s.rows_in:,} → {s.rows_out:,} rows"
            items.append({"n": i + 1, "title": label, "detail": self.describe_step(s.operation_id, s.params),
                          "latest": False, "on": bool(getattr(s, "enabled", True)), "op": s.operation_id,
                          "isSource": False, "rows": rows, "rowNote": note[1] if note else "",
                          "rowLevel": note[0] if note else ""})
        items[-1]["latest"] = True
        return items

    def describe_step(self, op: str, p: dict) -> str:
        from caatmaster.services.operation_forms import describe_step
        return describe_step(op, p)

    # ================================================================ properties
    @Property("QVariantList", notify=datasetChanged)
    def highlightedColumns(self):
        cols = list(self._frame.columns)
        return [cols.index(c) for c in self._highlight if c in cols]

    @Property("QVariantList", notify=datasetChanged)
    def columnProfiles(self):
        return column_profiles(self._frame, self._highlight) if self._frame.width else []

    @Property("QVariantList", notify=sqlChanged)
    def sqlColumnProfiles(self):
        return column_profiles(self.sqlResult.frame) if self.sqlResult.frame.width else []

    @Property(bool, notify=datasetChanged)
    def hasDataset(self):
        return self.dataset is not None

    @Property(str, notify=datasetChanged)
    def datasetId(self):
        return self.dataset.id if self.dataset else ""

    @Property(str, notify=datasetChanged)
    def datasetName(self):
        return self.dataset.name if self.dataset else ""

    @Property(str, notify=datasetChanged)
    def datasetSqlName(self):
        return sql_name(self.dataset.name) if self.dataset else ""

    @Property(str, notify=datasetChanged)
    def completeness(self):
        """'N records in file · N loaded · N rejected' for an imported dataset."""
        from caatmaster.services.report_data import completeness
        return completeness(self.dataset) if self.dataset else ""

    @Property(str, notify=datasetChanged)
    def completenessTone(self):
        from caatmaster.core.safe_import import ImportReport
        rep = ImportReport.from_dict(self.dataset.import_report) if self.dataset else None
        if not rep:
            return ""
        return "success" if rep.reconciles and not rep.rows_rejected and rep.contract_passed else "warning"

    @Property(bool, notify=datasetChanged)
    def canRefresh(self):
        d = self.dataset
        return bool(d and (d.can_refresh() or d.recipe_kind() == "derived"))

    @Property(str, notify=datasetChanged)
    def datasetKind(self):
        return self.dataset.recipe_kind() if self.dataset else ""

    @Property(str, notify=datasetChanged)
    def staleNote(self):
        """Why the active dataset is out of date, or ""."""
        from caatmaster.core.dataset_graph import stale_datasets, parents_of, is_stale
        d = self.dataset
        if not d or not self.project:
            return ""
        try:
            stale = {x.id for x in stale_datasets(self.project)}
        except Exception:
            return ""
        if d.id not in stale:
            return ""
        memo: Dict[str, str] = {}
        changed = [p.name for p in parents_of(self.project, d) if p.id in stale or is_stale(self.project, d, memo)]
        names = ", ".join(dict.fromkeys(changed)) or "its parents"
        return f"Built from an older version of {names}."

    @Property(int, notify=datasetChanged)
    def staleCount(self):
        from caatmaster.core.dataset_graph import stale_datasets
        try:
            return len(stale_datasets(self.project)) if self.project else 0
        except Exception:
            return 0

    @Property("QVariantMap", notify=datasetChanged)
    def lineage(self):
        """Nodes and edges for the lineage view, laid out in columns."""
        from caatmaster.core.dataset_graph import depth_map, stale_datasets, GraphError
        from caatmaster.services.report_data import completeness
        if not self.project:
            return {"nodes": [], "edges": [], "columns": 0}
        try:
            depth = depth_map(self.project)
            stale = {d.id for d in stale_datasets(self.project)}
        except GraphError as e:
            return {"nodes": [], "edges": [], "columns": 0, "error": str(e)}
        nodes, rows_in_col = [], {}
        for d in sorted(self.project.list_datasets(), key=lambda x: (depth.get(x.id, 0), x.metadata.get("created_at", ""))):
            col = depth.get(d.id, 0)
            row = rows_in_col.get(col, 0)
            rows_in_col[col] = row + 1
            kind = d.recipe_kind()
            if kind == "input":
                src = (Path(d.source_file_path).name if d.source_file_path else "Created in CaatMaster")
                when = ((d.import_report or {}).get("read_at") or d.metadata.get("built_at") or d.metadata.get("created_at") or "")
            else:
                label = self._registry.get(d.source_operation or "", {}).get("display_name") or \
                    {"sql_query": "SQL query", "duplicate": "Copy", "ai_agent": "AI assistant"}.get(d.source_operation or "", d.source_operation or "")
                src = label + (f" · {d.source_output}" if d.source_output else "")
                when = d.metadata.get("built_at") or d.metadata.get("created_at") or ""
            steps = len(d.transformation_pipeline.steps) if d.transformation_pipeline else 0
            nodes.append({"id": d.id, "name": d.name, "kind": kind, "col": col, "row": row,
                          "rows": f"{self._safe_rows(d):,}", "source": src, "steps": steps,
                          "when": str(when)[:16].replace("T", " "), "stale": d.id in stale,
                          "completeness": completeness(d),
                          "active": bool(self.dataset and d.id == self.dataset.id)})
        edges = [{"from": p, "to": d.id} for d in self.project.list_datasets()
                 for p in (d.source_dataset_ids or []) if p in self.project.datasets]
        return {"nodes": nodes, "edges": edges, "columns": (max(depth.values()) + 1) if depth else 0,
                "maxRows": max(rows_in_col.values()) if rows_in_col else 0}

    @Property(int, notify=datasetChanged)
    def rowCount(self):
        return self._frame.height

    @Property(int, notify=datasetChanged)
    def columnCount(self):
        return self._frame.width

    @Property(int, notify=datasetChanged)
    def stepCount(self):
        return len(self.pipeline.steps) if self.pipeline else 0

    @Property(int, notify=datasetChanged)
    def datasetCount(self):
        return len(self.project.datasets) if self.project else 0

    @Property(str, notify=datasetChanged)
    def flagSummary(self):
        """Counts of rows marked by audit flag columns (bool columns named *flag*)."""
        df = self._frame
        parts = []
        for c, t in df.schema.items():
            if t == pl.Boolean and ("flag" in c.lower() or c.lower().startswith("is_")):
                n = int(df[c].sum() or 0)
                if n:
                    parts.append(f"{c.replace('_', ' ')} {n:,}")
        return " · ".join(parts[:3])

    @Property("QVariantList", notify=datasetChanged)
    def datasetNames(self):
        return [{"id": d["id"], "name": d["name"], "rows": d["rows"]} for d in self._dataset_tree()]

    @Property("QVariantList", notify=datasetChanged)
    def otherDatasetNames(self):
        if not self.project:
            return []
        return [d.name for d in self.project.list_datasets() if not self.dataset or d.id != self.dataset.id]

    @Property("QVariantList", notify=datasetChanged)
    def columnNames(self):
        return list(self._frame.columns)

    @Property("QVariantList", notify=datasetChanged)
    def columnTypes(self):
        return [{"name": c, "kind": numeric_kind(t)} for c, t in self._frame.schema.items()]

    # ---------------------------------------------------------------- inspector
    @Property(str, notify=inspectChanged)
    def inspectColumn(self):
        return self._inspect_col

    @Slot(str)
    def setInspectColumn(self, name: str):
        if name in self._frame.columns:
            self._inspect_col = name
            self.inspectChanged.emit()

    @Property(str, notify=inspectChanged)
    def inspectKind(self):
        c = self._inspect_col
        return numeric_kind(self._frame.schema[c]) if c in self._frame.columns else ""

    @Property("QVariantList", notify=inspectChanged)
    def inspectHistogram(self):
        """18 bins: log-scaled magnitudes for numbers, top values for text."""
        c = self._inspect_col
        if c not in self._frame.columns:
            return []
        s = self._frame[c].drop_nulls()
        if s.dtype.is_numeric():
            vals = s.cast(pl.Float64).abs()
            vals = vals.filter(vals > 0)
            if vals.len() == 0:
                return []
            vals = vals.log10()
            lo, hi = float(vals.min()), float(vals.max())
            bins = [0] * 18
            for v in vals.to_list():
                bins[min(17, int((v - lo) / (hi - lo + 1e-9) * 18))] += 1
        else:
            vc = s.cast(pl.Utf8).value_counts(sort=True).head(18)
            bins = vc["count"].to_list()
        top = max(bins) if bins else 1
        return [b / (top or 1) for b in bins]

    @Property("QVariantList", notify=inspectChanged)
    def inspectStats(self):
        c = self._inspect_col
        if c not in self._frame.columns:
            return []
        s = self._frame[c]
        nulls = s.null_count()
        if s.dtype.is_numeric():
            a = s.cast(pl.Float64)

            def short(v):
                if v is None:
                    return "—"
                return f"{v / 1e6:,.2f}m" if abs(v) >= 1e7 else f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.2f}"
            return [{"k": "Min", "v": short(a.min())}, {"k": "Median", "v": short(a.median())},
                    {"k": "Max", "v": short(a.max())}, {"k": "Mean", "v": short(a.mean())},
                    {"k": "Negative", "v": f"{int((a < 0).sum()):,}"}, {"k": "Empty", "v": f"{nulls:,}"}]
        if s.dtype in (pl.Date, pl.Datetime):
            return [{"k": "Earliest", "v": str(s.min())[:10]}, {"k": "Latest", "v": str(s.max())[:10]},
                    {"k": "Distinct", "v": f"{s.n_unique():,}"}, {"k": "Empty", "v": f"{nulls:,}"}]
        top = s.drop_nulls().cast(pl.Utf8).mode()
        return [{"k": "Distinct", "v": f"{s.n_unique():,}"}, {"k": "Empty", "v": f"{nulls:,}"},
                {"k": "Most common", "v": (top[0] if top.len() else "—")[:18]},
                {"k": "Longest", "v": f"{int(s.cast(pl.Utf8).str.len_chars().max() or 0)} chars"}]

    @Property("QVariantList", notify=inspectChanged)
    def inspectTopValues(self):
        c = self._inspect_col
        if c not in self._frame.columns or self._frame.height == 0:
            return []
        vc = self._frame[c].cast(pl.Utf8).fill_null("(empty)").value_counts(sort=True).head(8)
        total = self._frame.height
        return [{"value": str(v), "count": f"{n:,}", "share": n / total}
                for v, n in zip(vc[c].to_list(), vc["count"].to_list())]

    # ================================================================ reports & findings
    @Slot(int, result="QVariant")
    def stepReport(self, n: int):
        """Engine analysis report for step n (1-based) of the active dataset."""
        from . import reports
        p = self.pipeline
        if not p or not (1 <= n <= len(p.steps)):
            return None
        s = p.steps[n - 1]
        try:
            return reports.build(s.operation_id, p.apply(n), s.params, getattr(s, "metrics", {}) or {})
        except Exception as e:
            return {"title": "Report unavailable", "summary": [], "tables": [], "notes": [str(e)], "chart": None, "verdict": ""}

    @Property("QVariantList", notify=datasetChanged)
    def findings(self):
        """Findings raised now, joined with the findings register (status,
        owner, response, due date), then register items no longer raised."""
        from . import reports
        from caatmaster.core import findings_register as fr
        raw = reports.findings(self.project, self.dataset.id if self.dataset else "", self._frame)
        return fr.merge(self.project, raw) if self.project else raw

    @Property("QVariantList", constant=True)
    def findingStatuses(self):
        from caatmaster.core.findings_register import STATUSES
        return STATUSES

    @Slot(str, str, "QVariant", result=str)
    def updateFinding(self, key: str, field: str, value):
        """Set status, owner, response, due date, severity, notes or
        communicate on a finding. Returns "" or the error."""
        from caatmaster.core import findings_register as fr
        if not self.project:
            return "Open a project first"
        current = next((f for f in self.findings if f.get("key") == key), None)
        try:
            fr.update(self.project, key, field, value, finding=current if current and current.get("raised") else None)
        except ValueError as e:
            return str(e)
        self._mark_dirty()
        self.datasetChanged.emit()
        return ""

    @Slot(str, str)
    def showFindingRows(self, ds_id: str, column: str):
        """Fill the findings grid with the flagged rows of one flag column."""
        if not self.project or ds_id not in self.project.datasets:
            return
        d = self.project.datasets[ds_id]
        if column.startswith("__"):
            from caatmaster.services.report_data import import_finding_rows
            rows = import_finding_rows(d, column)
            rows = rows if rows is not None else pl.DataFrame()
            self.findingGrid.set_frame(rows.head(5000), [])
            self._finding_profiles = column_profiles(rows, []) if rows.width else []
            self.findingChanged.emit()
            return
        df = self._frame if self.dataset and d.id == self.dataset.id else d.get_current_dataframe()
        if column in df.columns:
            rows = df.filter(pl.col(column))
            self.findingGrid.set_frame(rows.head(5000), [column])
            self._finding_profiles = column_profiles(rows, [column])
            self.findingChanged.emit()

    @Property("QVariantList", notify=findingChanged)
    def findingProfiles(self):
        return self._finding_profiles

    @Slot(str, int)
    def openStepReport(self, ds_id: str, n: int):
        self.selectDataset(ds_id)
        self.reportRequested.emit(n)

    @Property("QVariantList", notify=datasetChanged)
    def testRuns(self):
        """Every test step across the project's datasets: those with an
        analysis report, every audit or financial step, and any step that ran
        whole-dataset checks."""
        from . import reports
        out = []
        if not self.project:
            return out
        for d in self.project.list_datasets():
            for i, s in enumerate(d.transformation_pipeline.steps if d.transformation_pipeline else []):
                cat = self._registry.get(s.operation_id, {}).get("category")
                if (reports.has_report(s.operation_id) or cat in ("audit", "financial")
                        or (getattr(s, "metrics", None) or {}).get("checks")):
                    out.append({"dataset": d.name, "datasetId": d.id, "n": i + 1,
                                "title": self._registry.get(s.operation_id, {}).get("display_name", s.operation_id),
                                "detail": self.describe_step(s.operation_id, s.params),
                                "when": s.timestamp.strftime("%d %b, %H:%M") if getattr(s, "timestamp", None) else ""})
        return out[::-1]

    @Property("QVariantList", notify=datasetChanged)
    def stepsWithReports(self):
        from . import reports
        if not self.pipeline:
            return []
        return [i + 1 for i, s in enumerate(self.pipeline.steps) if reports.has_report(s.operation_id)]

    # ================================================================ steps
    @Slot()
    def undoStep(self):
        if self.pipeline and self.pipeline.steps:
            title = self._registry.get(self.pipeline.steps[-1].operation_id, {}).get("display_name", "step")
            self.pipeline.remove_last_step()
            self._mark_dirty()
            self._refresh()
            self.toast.emit(f"Undid {title}", "info")

    @Slot(int)
    def deleteStep(self, n: int):
        """Remove step n (1-based) and replay the steps after it."""
        p = self.pipeline
        if not p or not (1 <= n <= len(p.steps)):
            return
        del p.steps[n - 1]
        for i, s in enumerate(p.steps):
            s.step_number = i + 1
        p._cache = {0: p.original_df}
        self._mark_dirty()
        self._refresh()
        self.toast.emit(f"Removed step {n}", "info")

    @Slot(int, bool)
    def setStepEnabled(self, n: int, enabled: bool):
        if self.pipeline and 1 <= n <= len(self.pipeline.steps):
            self.pipeline.set_step_enabled(n, enabled)
            self._mark_dirty()
            self._refresh()

    @Slot(int, int)
    def moveStep(self, n: int, delta: int):
        p = self.pipeline
        if not p:
            return
        i, j = n - 1, n - 1 + delta
        if 0 <= i < len(p.steps) and 0 <= j < len(p.steps):
            p.steps[i], p.steps[j] = p.steps[j], p.steps[i]
            for k, s in enumerate(p.steps):
                s.step_number = k + 1
            p._cache = {0: p.original_df}
            self._mark_dirty()
            self._refresh()

    def add_step(self, op: str, params: dict, toast: bool = True) -> List[str]:
        before = set(self._frame.columns)
        self.pipeline.add_step(op, params)
        try:
            after = self.pipeline.apply()
        except Exception:
            self.pipeline.remove_last_step()
            raise
        created = [c for c in after.columns if c not in before]
        self._mark_dirty()
        self._refresh(highlight=created)
        if toast:
            label = self._registry.get(op, {}).get("display_name", op)
            extra = f" · {len(created)} new column{'s' if len(created) != 1 else ''}" if created else ""
            self.toast.emit(f"{label} added as step {len(self.pipeline.steps)}{extra}", "success")
        return created

    # ================================================================ split column
    _DELIMS = {"Space": " ", "Comma": ",", "Tab": "\t", "Pipe": "|", "Semicolon": ";", "Dash": "-"}

    def _delimiter(self, choice: str, custom: str) -> str:
        return custom if choice == "Custom" else self._DELIMS.get(choice, " ")

    @Slot(str, str, str, int)
    def previewSplit(self, column: str, choice: str, custom: str, max_splits: int):
        df = self._frame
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
        if not self.pipeline:
            return
        try:
            delim = self._delimiter(choice, custom)
            created = self.add_step("split_columns_by_delimiter", {
                "column": column, "delimiter": "custom", "custom_delimiter": delim, "max_splits": max_splits},
                toast=False)
            rename = {o: n for o, n in zip(created, [name1, name2]) if n and n != o}
            if rename:
                self.add_step("rename_columns", {
                    "renames": [{"old_name": o, "new_name": n} for o, n in rename.items()]}, toast=False)
            new_cols = [rename.get(c, c) for c in created]
            self._refresh(highlight=new_cols)
            self.toast.emit(f"Split {column} into {len(new_cols)} columns · step {len(self.pipeline.steps)}", "success")
        except Exception as e:
            self.toast.emit(f"Split failed: {e}", "error")

    # ================================================================ export
    @Slot(str, str)
    def exportData(self, which: str, path: str):
        """which: 'dataset' (current state of the active dataset) or 'sql' (last query result)."""
        from caatmaster.services.export_service import ExportService
        path = self._local(path)
        df = self.sqlResult.frame if which == "sql" else self._frame
        if not df.width:
            self.toast.emit("Nothing to export", "info")
            return
        try:
            out = ExportService().export_dataframe(df, path)
            self.toast.emit(f"Exported {df.height:,} rows to {Path(out).name}", "success")
        except Exception as e:
            self.toast.emit(f"Export failed: {e}", "error")

    # ================================================================ SQL
    def _substitute(self, query: str) -> str:
        params = self.project.parameters if self.project else {}

        def literal(m):
            if m.group(1) not in params:
                raise ValueError(f"Unknown parameter {{{{{m.group(1)}}}}}")
            v = params[m.group(1)]
            return repr(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'"
        return re.sub(r"\{\{\s*(\w+)\s*\}\}", literal, query)

    @Slot(str)
    def runSql(self, query: str):
        from caatmaster.services.sql_query_service import SQLQueryService
        svc = SQLQueryService()
        if self.project:
            for d in self.project.list_datasets():
                try:
                    frame = self._frame if (self.dataset and d.id == self.dataset.id) else d.get_current_dataframe()
                    svc.register_dataframe(sql_name(d.name), frame)
                except Exception:
                    pass
        t0 = time.perf_counter()
        try:
            result = svc.execute_query(self._substitute(query))
            ms = (time.perf_counter() - t0) * 1000
            self.sqlResult.set_frame(result)
            self.sqlProfiles.set_items(column_profiles(result))
            self._sql_info = f"{result.height:,} rows · {ms:,.0f} ms · DuckDB"
            self._sql_error = ""
        except Exception as e:
            self._sql_error = str(e)
            self._sql_info = ""
        self.sqlChanged.emit()

    @Slot(str, str)
    def sqlResultToDataset(self, query: str, name: str):
        if self.sqlResult.frame.width and self.project:
            # The query names tables by dataset name, and datasets can be
            # renamed: record which dataset each table name meant.
            tables = {sql_name(d.name): d.id for d in self.project.list_datasets()
                      if re.search(rf"\b{re.escape(sql_name(d.name))}\b", query, flags=re.IGNORECASE)}
            parents = list(dict.fromkeys(tables.values())) or ([self.dataset.id] if self.dataset else [])
            self.add_derived_dataset(name or "Query_result", self.sqlResult.frame, parents, "sql_query",
                                     {"query": query, "tables": tables})
            self.toast.emit(f"Created dataset {self.dataset.name}", "success")

    @Slot(str)
    def sqlAsStep(self, query: str):
        """Apply the query to the active dataset as a 'SQL Query' step (table name: df)."""
        if not self.pipeline:
            return
        try:
            q = re.sub(rf"\b{re.escape(self.datasetSqlName)}\b", "df", query, flags=re.IGNORECASE)
            self.add_step("sql_query", {"query": q})
        except Exception as e:
            self.toast.emit(f"Couldn't add the query as a step: {e}", "error")

    @Property(str, notify=sqlChanged)
    def sqlInfo(self):
        return self._sql_info

    @Property(str, notify=sqlChanged)
    def sqlError(self):
        return self._sql_error

    @Property(int, notify=sqlChanged)
    def sqlRowCount(self):
        return self.sqlResult.frame.height

    @Property("QVariantList", notify=datasetChanged)
    def parameters(self):
        if not self.project:
            return []
        return [{"k": k, "v": _fmt_value(v), "raw": v} for k, v in self.project.parameters.items()]

    @Property("QVariantList", notify=datasetChanged)
    def schemaTables(self):
        """Every dataset as a SQL table, active one first, with its columns."""
        if not self.project:
            return []
        out = []
        for d in self.project.list_datasets():
            active = bool(self.dataset and d.id == self.dataset.id)
            try:
                schema = (self._frame if active else d.get_current_dataframe()).schema
                rows = self._frame.height if active else d.get_current_dataframe().height
            except Exception:
                schema, rows = {}, 0
            out.append({"name": sql_name(d.name), "rows": f"{rows:,}", "active": active,
                        "columns": [{"name": c, "type": self._sql_type(t)} for c, t in schema.items()]})
        out.sort(key=lambda t: not t["active"])
        return out

    @staticmethod
    def _sql_type(t) -> str:
        s = str(t)
        if t == pl.Utf8 or s.startswith("String"):
            return "VARCHAR"
        if t == pl.Boolean:
            return "BOOLEAN"
        return s.split("(")[0].upper()

    @Slot(QObject)
    def attachSqlHighlighter(self, quick_document):
        if isinstance(quick_document, QQuickTextDocument):
            self._highlighters.append(SqlHighlighter(quick_document.textDocument(), self._colors()))

    @Slot()
    def refreshHighlighters(self):
        for h in self._highlighters:
            h.set_colors(self._colors())
