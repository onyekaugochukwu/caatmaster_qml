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
            ("tests", "Test results"), ("findings", "Findings"), ("register", "Findings register"), ("charts", "Charts")]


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

    def _chart_png(self, c: dict) -> bytes:
        ds = self.project.datasets.get(c.get("datasetId", ""))
        if ds is None:
            ds = next((d for d in self.project.list_datasets() if d.name == c.get("dataset")), None)
        if ds is None:
            raise ValueError("dataset no longer exists")
        return self.render_chart(c["type"], c["params"], ds.get_current_dataframe(), (8.0, 4.2), c.get("title", ""))

    def _build_report(self, title: str, author: str, include: List[str]) -> tuple:
        """Returns (html_with_placeholders, {placeholder: png bytes}) from the engine's report builder."""
        from caatmaster.services.engagement_report import build_html
        return build_html(self.project, title, author, include, chart_png=self._chart_png,
                          colors=self._colors(), embed_images=False)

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
            from caatmaster.services.engagement_report import write_workbook
            path = write_workbook(self.project, path)
            self.toast.emit(f"Workbook saved: {Path(path).name}", "success")
        except Exception as ex:
            self.toast.emit(f"Couldn't build the workbook: {ex}", "error")

    # ================================================================ ML models
    @Property("QVariantList", notify=reportsChanged)
    def mlModels(self):
        try:
            from caatmaster.services.ml_model_service import MLModelService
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
            from caatmaster.services.ml_model_service import MLModelService
            MLModelService().delete_model(mid)
            self.reportsChanged.emit()
            self.toast.emit("Model deleted", "info")
        except Exception as ex:
            self.toast.emit(f"Couldn't delete the model: {ex}", "error")

    # ================================================================ settings
    @Property("QVariantMap", notify=settingsChanged)
    def settings(self):
        from caatmaster.core import app_settings
        return {"authEnabled": bool(app_settings.get("auth/enabled", False, type_=bool)),
                "author": str(app_settings.get("report/author", "") or ""),
                "density": str(app_settings.get("ui/density", "compact") or "compact"),
                "theme": str(app_settings.get("ui/theme", "") or "")}

    @Slot(str, "QVariant")
    def setSetting(self, key: str, value):
        from caatmaster.core import app_settings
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
        import caatmaster
        commit = caatmaster.build_commit()
        return {"engine": caatmaster.__version__ + (f" ({commit})" if commit else ""),
                "python": platform.python_version(), "qt": PySide6.__version__, "polars": pl.__version__,
                "duckdb": duckdb.__version__, "os": f"{platform.system()} {platform.release()}"}

    # ================================================================ sign-in
    def _auth(self):
        from caatmaster.services.auth_service import AuthService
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
