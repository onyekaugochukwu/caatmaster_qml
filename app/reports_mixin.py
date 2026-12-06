"""Engagement report (HTML / PDF / Excel) assembled from the project:
overview, parameters, datasets, audit trail, test reports, findings and
pinned charts. Also app settings, ML model inventory and sign-in, which
the Settings screen drives."""
from __future__ import annotations

import base64
import html
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import polars as pl
from PySide6.QtCore import Property, QUrl, Signal, Slot

from .ai import AiMixin
from . import reports

SECTIONS = [("overview", "Engagement overview"), ("datasets", "Datasets and sources"), ("trail", "Audit trail"),
            ("tests", "Test results"), ("findings", "Findings"), ("charts", "Charts")]


class ReportsMixin(AiMixin):
    reportsChanged = Signal()
    settingsChanged = Signal()
    authChanged = Signal()

    def _init_reports(self):
        self._user = None
        self.aiChanged.connect(self.settingsChanged)

    # ================================================================ report
    @Property("QVariantList", constant=True)
    def reportSections(self):
        return [{"key": k, "label": l} for k, l in SECTIONS]

    @Property("QVariantList", notify=reportsChanged)
    def pinnedCharts(self):
        if not self.project:
            return []
        return [{"id": c["id"], "title": c.get("title") or c["type"].replace("_", " ").title(),
                 "dataset": c.get("dataset", ""), "type": c["type"]} for c in self.project.metadata.get("charts", [])]

    @Slot(str)
    def unpinChart(self, cid: str):
        if self.project:
            self.project.metadata["charts"] = [c for c in self.project.metadata.get("charts", []) if c["id"] != cid]
            self._mark_dirty()
            self.reportsChanged.emit()

    def _all_test_reports(self) -> List[Dict[str, Any]]:
        out = []
        for d in self.project.list_datasets():
            p = d.transformation_pipeline
            for i, s in enumerate(p.steps if p else []):
                if reports.has_report(s.operation_id):
                    try:
                        r = reports.build(s.operation_id, p.apply(i + 1), s.params, getattr(s, "metrics", {}) or {})
                    except Exception as e:
                        r = {"title": s.operation_id, "summary": [], "tables": [], "notes": [str(e)], "chart": None, "verdict": ""}
                    r["dataset"], r["step"] = d.name, i + 1
                    out.append(r)
        return out

    def _chart_png(self, c: dict) -> bytes:
        ds = self.project.datasets.get(c.get("datasetId", ""))
        if ds is None:
            ds = next((d for d in self.project.list_datasets() if d.name == c.get("dataset")), None)
        if ds is None:
            raise ValueError("dataset no longer exists")
        return self.render_chart(c["type"], c["params"], ds.get_current_dataframe(), (8.0, 4.2), c.get("title", ""))

    def _benford_png(self, chart: dict) -> bytes:
        import io
        import matplotlib.pyplot as plt
        with plt.rc_context(self._rc()):
            fig, ax = plt.subplots(figsize=(8, 3.4))
            x = range(len(chart["labels"]))
            ax.bar(x, chart["actual"], width=0.55, label=chart["actualLabel"])
            ax.plot(x, chart["expected"], color=self._colors()["warning"], marker="o", linewidth=2, label=chart["expectedLabel"])
            ax.set_xticks(list(x), chart["labels"])
            ax.set_ylabel("%")
            ax.legend()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
            plt.close(fig)
        return buf.getvalue()

    def _build_report(self, title: str, author: str, include: List[str]) -> tuple:
        """Returns (html_with_placeholders, {placeholder: png bytes})."""
        p = self.project
        images: Dict[str, bytes] = {}
        e = html.escape
        css = """body{font-family:'Segoe UI',Inter,Arial,sans-serif;color:#1d2433;font-size:10.5pt;line-height:1.45;margin:40px}
h1{font-size:24pt;margin:0 0 4px}h2{font-size:15pt;margin:28px 0 8px;border-bottom:1px solid #d9dde5;padding-bottom:4px}
h3{font-size:12pt;margin:18px 0 6px}.muted{color:#6b7280}.verdict{padding:8px 12px;background:#eef6ee;border-left:4px solid #2e7d32;font-weight:600}
.bad{background:#fdecec;border-left-color:#c62828}.warn{background:#fff6e5;border-left-color:#b26a00}
table{border-collapse:collapse;width:100%;margin:6px 0 12px}th,td{border:1px solid #d9dde5;padding:4px 8px;text-align:left;font-size:9.5pt}
th{background:#f3f5f8}td.n{text-align:right}img{max-width:100%}"""
        out = [f"<html><head><meta charset='utf-8'><title>{e(title)}</title><style>{css}</style></head><body>",
               f"<h1>{e(title)}</h1><p class='muted'>{e(p.client_name or '')}{' · ' if p.client_name else ''}{e(p.name)}<br>"
               f"Prepared by {e(author or 'CaatMaster')} · {datetime.now():%d %B %Y, %H:%M}</p>"]

        def table(cols, rows):
            h = "".join(f"<th>{e(str(c))}</th>" for c in cols)
            b = "".join("<tr>" + "".join(f"<td class='{'n' if _num(v) else ''}'>{e(str(v))}</td>" for v in r) + "</tr>" for r in rows)
            return f"<table width='100%' cellspacing='0' cellpadding='4'><tr>{h}</tr>{b}</table>"

        def _num(v):
            try:
                float(str(v).replace(",", ""))
                return True
            except ValueError:
                return False

        if "overview" in include:
            info = self.projectInfo
            out.append("<h2>Engagement overview</h2>")
            out.append(table(["Item", "Value"], [["Project", p.name], ["Client", p.client_name or "—"],
                                                ["Engagement", info.get("type", "")], ["Phase", info.get("phase", "").title()],
                                                ["Datasets", len(p.datasets)], ["Last modified", info.get("modified", "")]]))
            if p.parameters:
                out.append("<h3>Parameters</h3>" + table(["Parameter", "Value"], [[k, f"{v:,}" if isinstance(v, (int, float)) else v]
                                                                                for k, v in p.parameters.items()]))
        if "datasets" in include:
            out.append("<h2>Datasets and sources</h2>")
            rows = []
            for d in p.list_datasets():
                try:
                    df = d.get_current_dataframe()
                    r, c = f"{df.height:,}", df.width
                except Exception:
                    r, c = "—", "—"
                src = Path(d.source_file_path).name if d.source_file_path else (d.source_operation or "created in CaatMaster")
                rows.append([d.name, src, r, c, len(d.transformation_pipeline.steps) if d.transformation_pipeline else 0])
            out.append(table(["Dataset", "Source", "Rows", "Columns", "Steps"], rows))
        if "trail" in include:
            out.append("<h2>Audit trail</h2><p class='muted'>Every transformation is replayable from the source data.</p>")
            for d in p.list_datasets():
                steps = d.transformation_pipeline.steps if d.transformation_pipeline else []
                if not steps:
                    continue
                out.append(f"<h3>{e(d.name)}</h3>")
                out.append(table(["#", "Step", "Detail", "When"], [[i + 1, self._registry.get(s.operation_id, {}).get("display_name", s.operation_id)
                                                                    + ("" if getattr(s, "enabled", True) else " (disabled)"),
                                                                    self.describe_step(s.operation_id, s.params),
                                                                    s.timestamp.strftime("%d %b %Y %H:%M") if getattr(s, "timestamp", None) else ""]
                                                                   for i, s in enumerate(steps)]))
        if "tests" in include:
            reps = self._all_test_reports()
            out.append("<h2>Test results</h2>" + ("" if reps else "<p class='muted'>No tests have been run.</p>"))
            for i, r in enumerate(reps):
                out.append(f"<h3>{e(r['title'])} <span class='muted'>· {e(r['dataset'])}, step {r['step']}</span></h3>")
                if r.get("verdict"):
                    v = r["verdict"].lower()
                    cls = "bad" if ("non" in v or "investigate" in v) else "warn" if "marginal" in v else ""
                    out.append(f"<p class='verdict {cls}'>{e(r['verdict'])}</p>")
                out.append(table(["Measure", "Value"], [[s["k"], s["v"]] for s in r["summary"] if "verdict" not in s["k"].lower()]))
                if r.get("chart"):
                    key = f"img_test_{i}"
                    images[key] = self._benford_png(r["chart"])
                    out.append(f"<p><img src='{key}' width='640'></p>")
                for t in r["tables"]:
                    out.append(f"<p><b>{e(t['name'])}</b>{' (first 20 rows)' if len(t['rows']) > 20 else ''}</p>" + table(t["columns"], t["rows"][:20]))
                for n in r["notes"]:
                    out.append(f"<p class='muted'>{e(n)}</p>")
        if "findings" in include:
            fs = self.findings
            out.append("<h2>Findings</h2>" + ("" if fs else "<p class='muted'>No rows were flagged.</p>"))
            if fs:
                out.append(table(["Flag", "Dataset", "Flagged rows", "Of", "Share"],
                                 [[f["column"].replace("_", " "), f["dataset"], f"{f['count']:,}", f"{f['total']:,}", f"{f['share'] * 100:.1f}%"] for f in fs]))
        if "charts" in include:
            charts = p.metadata.get("charts", [])
            if charts:
                out.append("<h2>Charts</h2>")
            for i, c in enumerate(charts):
                try:
                    key = f"img_chart_{i}"
                    images[key] = self._chart_png(c)
                    out.append(f"<h3>{e(c.get('title') or c['type'].title())} <span class='muted'>· {e(c.get('dataset', ''))}</span></h3><p><img src='{key}' width='640'></p>")
                except Exception as ex:
                    out.append(f"<p class='muted'>Chart unavailable: {e(str(ex))}</p>")
        out.append("<p class='muted' style='margin-top:32px'>Generated by CaatMaster.</p></body></html>")
        return "".join(out), images

    @Slot(str, str, "QVariantList", str)
    def exportReport(self, title: str, author: str, include, path: str):
        if not self.project:
            return
        path = self._local(path)
        include = [str(x) for x in include]
        try:
            self._set_busy("Building report…")
            doc, images = self._build_report(title or self.project.name, author, include)
            ext = Path(path).suffix.lower()
            if ext == ".pdf":
                from PySide6.QtCore import QMarginsF, QSizeF
                from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPdfWriter, QTextDocument
                td = QTextDocument()
                for k, data in images.items():
                    td.addResource(QTextDocument.ImageResource, QUrl(k), QImage.fromData(data))
                td.setHtml(doc)
                w = QPdfWriter(path)
                w.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(16, 16, 16, 16), QPageLayout.Millimeter))
                w.setResolution(110)
                td.setPageSize(QSizeF(w.width(), w.height()))
                td.print_(w)
            else:
                if not ext:
                    path += ".html"
                for k, data in images.items():
                    doc = doc.replace(f"src='{k}'", f"src='data:image/png;base64,{base64.b64encode(data).decode()}'")
                Path(path).write_text(doc, encoding="utf-8")
            self.toast.emit(f"Report saved: {Path(path).name}", "success")
        except Exception as ex:
            self.toast.emit(f"Couldn't build the report: {ex}", "error")
        finally:
            self._set_busy("")

    @Slot(str)
    def exportAuditWorkbook(self, path: str):
        """Excel workbook: each test report on its own sheets (engine report_exporter) plus the audit trail."""
        if not self.project:
            return
        path = self._local(path)
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            sheets: Dict[str, pl.DataFrame] = {}
            trail = []
            for d in self.project.list_datasets():
                for i, s in enumerate(d.transformation_pipeline.steps if d.transformation_pipeline else []):
                    trail.append({"Dataset": d.name, "Step": i + 1,
                                  "Operation": self._registry.get(s.operation_id, {}).get("display_name", s.operation_id),
                                  "Detail": self.describe_step(s.operation_id, s.params),
                                  "Enabled": bool(getattr(s, "enabled", True))})
            sheets["Audit trail"] = pl.DataFrame(trail) if trail else pl.DataFrame({"Dataset": []})
            for r in self._all_test_reports():
                base = f"{r['dataset'][:12]} s{r['step']}"
                sheets[f"{base} summary"[:31]] = pl.DataFrame({"Measure": [s["k"] for s in r["summary"]], "Value": [s["v"] for s in r["summary"]]})
                for j, t in enumerate(r["tables"][:2]):
                    sheets[f"{base} t{j + 1}"[:31]] = pl.DataFrame([dict(zip(t["columns"], row)) for row in t["rows"]]) if t["rows"] else pl.DataFrame({c: [] for c in t["columns"]})
            f = self.findings
            sheets["Findings"] = pl.DataFrame([{k: x[k] for k in ("dataset", "column", "count", "total")} for x in f]) if f else pl.DataFrame({"dataset": []})
            import xlsxwriter  # noqa: F401  (polars needs it)
            with xlsxwriter.Workbook(path) as wb:
                for name, df in sheets.items():
                    df.write_excel(wb, worksheet=name, autofit=True)
            self.toast.emit(f"Workbook saved: {Path(path).name}", "success")
        except Exception as ex:
            self.toast.emit(f"Couldn't build the workbook: {ex}", "error")

    # ================================================================ ML models
    @Property("QVariantList", notify=reportsChanged)
    def mlModels(self):
        try:
            from services.ml_model_service import MLModelService
            out = []
            for m in MLModelService().get_models():
                out.append({"id": m.id, "name": getattr(m, "name", ""), "algorithm": getattr(m, "algorithm", ""),
                            "target": getattr(m, "target_column", "") or "", "metric": str(getattr(m, "accuracy", "") or getattr(m, "r2_score", "") or ""),
                            "created": str(getattr(m, "created_at", ""))[:16]})
            return out
        except Exception:
            return []

    @Slot(int)
    def deleteMlModel(self, mid: int):
        try:
            from services.ml_model_service import MLModelService
            MLModelService().delete_model(mid)
            self.reportsChanged.emit()
            self.toast.emit("Model deleted", "info")
        except Exception as ex:
            self.toast.emit(f"Couldn't delete the model: {ex}", "error")

    # ================================================================ settings
    @Property("QVariantMap", notify=settingsChanged)
    def settings(self):
        from core import app_settings
        return {"authEnabled": bool(app_settings.get("auth/enabled", False, type_=bool)),
                "author": str(app_settings.get("report/author", "") or ""),
                "density": str(app_settings.get("ui/density", "compact") or "compact"),
                "theme": str(app_settings.get("ui/theme", "") or "")}

    @Slot(str, "QVariant")
    def setSetting(self, key: str, value):
        from core import app_settings
        app_settings.set(key, value)
        self.settingsChanged.emit()

    @Property("QVariantList", notify=settingsChanged)
    def aiAuditLog(self):
        if not self.ai_manager:
            return []
        try:
            return [{"when": str(x.get("timestamp", ""))[:19].replace("T", " "), "provider": x.get("provider", ""),
                     "model": x.get("model", ""), "task": x.get("task_type", ""),
                     "prompt": (x.get("messages") or [{}])[-1].get("content", "")[:300] if isinstance(x.get("messages"), list) else "",
                     "response": str(x.get("response", ""))[:300]}
                    for x in reversed(self.ai_manager.get_audit_log(100))]
        except Exception:
            return []

    @Property("QVariantMap", constant=True)
    def about(self):
        import platform
        import duckdb
        import PySide6
        return {"python": platform.python_version(), "qt": PySide6.__version__, "polars": pl.__version__,
                "duckdb": duckdb.__version__, "os": f"{platform.system()} {platform.release()}"}

    # ================================================================ sign-in
    def _auth(self):
        from services.auth_service import AuthService
        if not hasattr(self, "_auth_service"):
            self._auth_service = AuthService()
            try:
                self._auth_service.create_default_admin()
            except Exception:
                pass
        return self._auth_service

    @Property(bool, notify=authChanged)
    def signInRequired(self):
        return bool(self.settings["authEnabled"]) and self._user is None

    @Property(str, notify=authChanged)
    def userName(self):
        if self._user:
            return getattr(self._user, "full_name", None) or getattr(self._user, "username", "")
        return self.settings["author"] or ""

    @Property(str, notify=authChanged)
    def userInitials(self):
        n = self.userName or "CaatMaster User"
        parts = [w for w in n.replace(".", " ").split() if w]
        return "".join(w[0] for w in parts[:2]).upper() or "CM"

    @Slot(str, str, result=bool)
    def signIn(self, username: str, password: str):
        try:
            if self._auth().login(username, password):
                self._user = self._auth().get_current_user()
                self.authChanged.emit()
                return True
        except Exception as ex:
            self.toast.emit(f"Sign-in failed: {ex}", "error")
            return False
        self.toast.emit("Wrong username or password", "error")
        return False

    @Slot()
    def signOut(self):
        try:
            self._auth().logout()
        except Exception:
            pass
        self._user = None
        self.authChanged.emit()
