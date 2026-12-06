"""Charts: the engine's VisualizationService rendered to PNG in the app's
theme (fonts, colours, grid), plus the chart catalogue for the builder."""
from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List

import polars as pl
from PySide6.QtCore import Property, QUrl, Signal, Slot

from .reports_mixin import ReportsMixin

CHART_INFO = {
    "column": ("Column", "Compare a value across categories, vertically", "chart"),
    "bar": ("Bar", "Ranked totals by category", "chart"),
    "line": ("Line", "Trends over time", "chart"),
    "area": ("Area", "Cumulative trend over time", "chart"),
    "scatter": ("Scatter", "Relationship between two numbers", "grid"),
    "histogram": ("Histogram", "Distribution of one number", "chart"),
    "box": ("Box plot", "Spread and outliers, optionally by group", "sliders"),
    "violin": ("Violin", "Distribution shape by group", "sliders"),
    "pie": ("Pie", "Share of a total", "chart"),
    "pareto": ("Pareto", "Which categories make up 80%", "chart"),
    "control": ("Control chart", "Values against mean and control limits", "chart"),
    "stacked_column": ("Stacked column", "Totals split by a second category", "chart"),
    "heatmap": ("Correlation heat map", "Correlation between numeric columns", "grid"),
    "qq": ("Q-Q plot", "Is a column normally distributed?", "grid"),
}
PARAM_LABELS = {"x_column": "X axis", "y_column": "Y axis", "y_columns": "Values", "category_column": "Category",
                "value_column": "Value", "color_column": "Colour by", "size_column": "Size by", "label_column": "Label",
                "group_column": "Group by", "stack_column": "Stack by", "column": "Column"}
NUMERIC_PARAMS = {"y_column", "value_column", "y_columns", "size_column", "column"}


class VizMixin(ReportsMixin):
    chartChanged = Signal()

    def _init_viz(self):
        self._init_reports()
        self._chart_dir = Path(tempfile.mkdtemp(prefix="caatmaster_charts_"))
        self._chart_url = ""
        self._chart_error = ""
        self._chart_meta: Dict[str, Any] = {}
        self._fonts_registered = False

    @Property("QVariantList", constant=True)
    def chartTypes(self):
        from services.ai_service import AGENT_CHART_TYPES
        out = []
        for key, spec in AGENT_CHART_TYPES.items():
            label, desc, icon = CHART_INFO.get(key, (key.title(), "", "chart"))
            params = [{"key": p, "label": PARAM_LABELS.get(p, p.replace("_", " ").title()), "required": True,
                       "multi": p == "y_columns", "numeric": p in NUMERIC_PARAMS} for p in spec["required"]]
            params += [{"key": p, "label": PARAM_LABELS.get(p, p.replace("_", " ").title()), "required": False,
                        "multi": False, "numeric": p in NUMERIC_PARAMS} for p in spec["optional"]]
            out.append({"key": key, "label": label, "description": desc, "icon": icon, "params": params})
        return out

    def _register_fonts(self):
        if self._fonts_registered:
            return
        from matplotlib import font_manager
        root = Path(__file__).resolve().parents[1] / "assets" / "fonts"
        for f in root.glob("*.ttf"):
            try:
                font_manager.fontManager.addfont(str(f))
            except Exception:
                pass
        self._fonts_registered = True

    def _rc(self) -> dict:
        c = self._colors()
        palette = [c["accent"], c["success"], c["warning"], c["danger"], c["text2"], c["accentHover"]]
        from cycler import cycler
        return {"figure.facecolor": c["surface"], "axes.facecolor": c["surface"], "savefig.facecolor": c["surface"],
                "axes.edgecolor": c["border"], "axes.labelcolor": c["text2"], "axes.titlecolor": c["text"],
                "axes.titleweight": 600, "axes.titlesize": 12, "axes.labelsize": 10,
                "xtick.color": c["text3"], "ytick.color": c["text3"], "xtick.labelsize": 9, "ytick.labelsize": 9,
                "grid.color": c["rowLine"], "grid.linewidth": 0.8, "axes.grid": True, "axes.spines.top": False,
                "axes.spines.right": False, "text.color": c["text"], "legend.frameon": False,
                "font.family": ["Inter", "DejaVu Sans"], "axes.prop_cycle": cycler(color=palette),
                "patch.edgecolor": c["surface"]}

    def render_chart(self, chart_type: str, params: dict, df: pl.DataFrame, size=(9.0, 5.0), title: str = "") -> bytes:
        import matplotlib.pyplot as plt
        from services.ai_service import AGENT_CHART_TYPES, validate_chart_params
        from services.visualization_service import VisualizationService
        ok, why = validate_chart_params(chart_type, params, df)
        if not ok:
            raise ValueError(why)
        self._register_fonts()
        viz = VisualizationService()     # sets its own style; ours goes on top
        with plt.rc_context(self._rc()):
            call = {k: v for k, v in params.items() if v not in (None, "", [])}
            call["figsize"] = size
            if title:
                call["title"] = title
            fig = getattr(viz, AGENT_CHART_TYPES[chart_type]["method"])(df, **call)
            for ax in fig.axes:
                ax.set_facecolor(self._colors()["surface"])
            data = viz.get_figure_as_image(fig)
            plt.close(fig)
        return data

    @Slot(str, "QVariantMap", float, float, str)
    def renderChart(self, chart_type: str, params, width: float, height: float, title: str):
        params = {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in dict(params).items()}
        try:
            w = max(4.0, width / 110.0)
            h = max(3.0, height / 110.0)
            data = self.render_chart(chart_type, params, self._frame, (w, h), title)
            path = self._chart_dir / f"{uuid.uuid4().hex}.png"
            path.write_bytes(data)
            self._chart_url = QUrl.fromLocalFile(str(path)).toString()
            self._chart_error = ""
            self._chart_meta = {"type": chart_type, "params": params, "title": title, "path": str(path),
                                "dataset": self.dataset.name if self.dataset else ""}
        except Exception as e:
            self._chart_error = str(e)
        self.chartChanged.emit()

    @Property(str, notify=chartChanged)
    def chartUrl(self):
        return self._chart_url

    @Property(str, notify=chartChanged)
    def chartError(self):
        return self._chart_error

    @Slot(str)
    def saveChartImage(self, path: str):
        import shutil
        if not self._chart_meta:
            return
        dest = self._local(path)
        if not dest.lower().endswith(".png"):
            dest += ".png"
        shutil.copy(self._chart_meta["path"], dest)
        self.toast.emit(f"Saved {Path(dest).name}", "success")

    @Slot()
    def pinChart(self):
        """Keep the chart in the project (re-rendered from data when reported)."""
        if not self.project or not self._chart_meta:
            return
        charts = self.project.metadata.setdefault("charts", [])
        m = dict(self._chart_meta)
        m.pop("path", None)
        m["id"] = uuid.uuid4().hex[:8]
        m["datasetId"] = self.dataset.id if self.dataset else ""
        charts.append(m)
        self._mark_dirty()
        self.reportsChanged.emit()
        self.toast.emit("Chart added to the project's report", "success")
