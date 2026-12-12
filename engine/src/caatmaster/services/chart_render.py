"""Render the engine's charts (VisualizationService) to PNG in a clean,
themeable style, plus the chart catalogue a chart builder needs.
Toolkit-free: callers set MPLBACKEND=Agg (or matplotlib.use("Agg"))."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional, Sequence, Tuple

import polars as pl

# Light theme close to Excel's / the Fluent light theme
DEFAULT_COLORS = {"surface": "#FFFFFF", "border": "#D9DDE5", "text": "#1D2433", "text2": "#4B5563",
                  "text3": "#6B7280", "rowLine": "#EEF0F4", "accent": "#5B5FDE", "success": "#2E7D32",
                  "warning": "#B26A00", "danger": "#C62828", "accentHover": "#4447C7"}

CHART_INFO = {
    "column": ("Column", "Compare a value across categories, vertically"),
    "bar": ("Bar", "Ranked totals by category"),
    "line": ("Line", "Trends over time"),
    "area": ("Area", "Cumulative trend over time"),
    "scatter": ("Scatter", "Relationship between two numbers"),
    "histogram": ("Histogram", "Distribution of one number"),
    "box": ("Box plot", "Spread and outliers, optionally by group"),
    "violin": ("Violin", "Distribution shape by group"),
    "pie": ("Pie", "Share of a total"),
    "pareto": ("Pareto", "Which categories make up 80%"),
    "control": ("Control chart", "Values against mean and control limits"),
    "stacked_column": ("Stacked column", "Totals split by a second category"),
    "heatmap": ("Correlation heat map", "Correlation between numeric columns"),
    "qq": ("Q-Q plot", "Is a column normally distributed?"),
}
PARAM_LABELS = {"x_column": "X axis", "y_column": "Y axis", "y_columns": "Values", "category_column": "Category",
                "value_column": "Value", "color_column": "Colour by", "size_column": "Size by", "label_column": "Label",
                "group_column": "Group by", "stack_column": "Stack by", "column": "Column"}
NUMERIC_PARAMS = {"y_column", "value_column", "y_columns", "size_column", "column"}


def chart_types() -> List[Dict[str, Any]]:
    from caatmaster.services.ai_service import AGENT_CHART_TYPES
    out = []
    for key, spec in AGENT_CHART_TYPES.items():
        label, desc = CHART_INFO.get(key, (key.title(), ""))
        params = [{"key": p, "label": PARAM_LABELS.get(p, p.replace("_", " ").title()), "required": True,
                   "multi": p == "y_columns", "numeric": p in NUMERIC_PARAMS} for p in spec["required"]]
        params += [{"key": p, "label": PARAM_LABELS.get(p, p.replace("_", " ").title()), "required": False,
                    "multi": False, "numeric": p in NUMERIC_PARAMS} for p in spec["optional"]]
        out.append({"key": key, "label": label, "description": desc, "params": params})
    return out


def rc(colors: Optional[Dict[str, str]] = None, fonts: Sequence[str] = ("Inter", "Segoe UI", "DejaVu Sans")) -> dict:
    from cycler import cycler
    c = {**DEFAULT_COLORS, **(colors or {})}
    palette = [c["accent"], c["success"], c["warning"], c["danger"], c["text2"], c["accentHover"]]
    return {"figure.facecolor": c["surface"], "axes.facecolor": c["surface"], "savefig.facecolor": c["surface"],
            "axes.edgecolor": c["border"], "axes.labelcolor": c["text2"], "axes.titlecolor": c["text"],
            "axes.titleweight": "bold", "axes.titlesize": 12, "axes.labelsize": 10,
            "xtick.color": c["text3"], "ytick.color": c["text3"], "xtick.labelsize": 9, "ytick.labelsize": 9,
            "grid.color": c["rowLine"], "grid.linewidth": 0.8, "axes.grid": True, "axes.spines.top": False,
            "axes.spines.right": False, "text.color": c["text"], "legend.frameon": False,
            "font.family": list(fonts), "axes.prop_cycle": cycler(color=palette), "patch.edgecolor": c["surface"]}


def render_png(chart_type: str, params: Dict[str, Any], df: pl.DataFrame, size: Tuple[float, float] = (9.0, 5.0),
               title: str = "", colors: Optional[Dict[str, str]] = None) -> bytes:
    import logging
    import matplotlib.pyplot as plt
    from caatmaster.services.ai_service import AGENT_CHART_TYPES, validate_chart_params
    from caatmaster.services.visualization_service import VisualizationService
    if chart_type not in AGENT_CHART_TYPES:
        raise ValueError(f"Unknown chart type '{chart_type}'")
    params = {k: v for k, v in (params or {}).items() if v not in (None, "", [])}
    ok, why = validate_chart_params(chart_type, params, df)
    if not ok:
        raise ValueError(why)
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    viz = VisualizationService()          # applies its own style; ours goes on top
    surface = {**DEFAULT_COLORS, **(colors or {})}["surface"]
    with plt.rc_context(rc(colors)):
        call = dict(params, figsize=size)
        if title:
            call["title"] = title
        fig = getattr(viz, AGENT_CHART_TYPES[chart_type]["method"])(df, **call)
        for ax in fig.axes:
            ax.set_facecolor(surface)
        data = viz.get_figure_as_image(fig)
        plt.close(fig)
    return data


def benford_png(chart: Dict[str, Any], colors: Optional[Dict[str, str]] = None) -> bytes:
    """Actual-vs-expected digit chart from report_data's chart dict."""
    import matplotlib.pyplot as plt
    c = {**DEFAULT_COLORS, **(colors or {})}
    with plt.rc_context(rc(colors)):
        fig, ax = plt.subplots(figsize=(8, 3.4))
        x = list(range(len(chart["labels"])))
        ax.bar(x, chart["actual"], width=0.55, label=chart.get("actualLabel", "Actual"))
        ax.plot(x, chart["expected"], color=c["warning"], marker="o", linewidth=2, label=chart.get("expectedLabel", "Expected"))
        ax.set_xticks(x, chart["labels"])
        ax.set_ylabel(chart.get("unit", ""))
        ax.legend()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
        plt.close(fig)
    return buf.getvalue()
