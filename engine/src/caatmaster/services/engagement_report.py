"""Engagement report for a Project: overview and parameters, datasets and
sources, audit trail, test results (engine report builders, Benford chart),
findings and pinned charts. As HTML (self-contained or with image
placeholders for a renderer such as QTextDocument) or as an Excel workbook.

Toolkit-free; shared by the QML client and the Excel add-in."""
from __future__ import annotations

import base64
import html
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import polars as pl

from caatmaster.services import report_data
from caatmaster.services.operation_forms import describe_step

SECTIONS = [("overview", "Engagement overview"), ("datasets", "Datasets and sources"), ("trail", "Audit trail"),
            ("tests", "Test results"), ("findings", "Findings"), ("register", "Findings register"),
            ("charts", "Charts")]

_CSS = """body{font-family:'Segoe UI',Inter,Arial,sans-serif;color:#1d2433;font-size:10.5pt;line-height:1.45;margin:40px}
h1{font-size:24pt;margin:0 0 4px}h2{font-size:15pt;margin:28px 0 8px;border-bottom:1px solid #d9dde5;padding-bottom:4px}
h3{font-size:12pt;margin:18px 0 6px}.muted{color:#6b7280}.verdict{padding:8px 12px;background:#eef6ee;border-left:4px solid #2e7d32;font-weight:600}
.bad{background:#fdecec;border-left-color:#c62828}.warn{background:#fff6e5;border-left-color:#b26a00}
table{border-collapse:collapse;width:100%;margin:6px 0 12px}th,td{border:1px solid #d9dde5;padding:4px 8px;text-align:left;font-size:9.5pt}
th{background:#f3f5f8}td.n{text-align:right}img{max-width:100%}"""


def _registry():
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    return OPERATION_REGISTRY


def _frame(d, overrides: Dict[str, pl.DataFrame]) -> pl.DataFrame:
    return overrides.get(d.id) if d.id in overrides else d.get_current_dataframe()


def test_reports(project) -> List[Dict[str, Any]]:
    out = []
    for d in project.list_datasets():
        p = d.transformation_pipeline
        for i, s in enumerate(p.steps if p else []):
            if report_data.has_report(s.operation_id):
                try:
                    r = report_data.build(s.operation_id, p.apply(i + 1), s.params, getattr(s, "metrics", {}) or {})
                except Exception as e:
                    r = {"title": s.operation_id, "summary": [], "tables": [], "notes": [str(e)], "chart": None, "verdict": ""}
                r["dataset"], r["step"] = d.name, i + 1
                out.append(r)
    return out


def project_findings(project, overrides: Optional[Dict[str, pl.DataFrame]] = None) -> List[Dict[str, Any]]:
    overrides = overrides or {}

    def frames():
        for d in project.list_datasets():
            try:
                df = _frame(d, overrides)
            except Exception:
                continue
            yield d.id, d.name, df, (d.transformation_pipeline.steps if d.transformation_pipeline else [])
    found = report_data.drop_inherited(report_data.findings(frames()), project)
    return report_data.import_findings(project.list_datasets()) + found


def build_html(project, title: str = "", author: str = "", include: Optional[List[str]] = None,
               chart_png: Optional[Callable[[dict], bytes]] = None, colors: Optional[Dict[str, str]] = None,
               embed_images: bool = True) -> Tuple[str, Dict[str, bytes]]:
    """Returns (html, images). With embed_images the PNGs are inlined as data
    URIs; otherwise <img src='img_…'> placeholders are left for the caller."""
    from caatmaster.services import chart_render
    include = include or [k for k, _ in SECTIONS]
    p = project
    reg = _registry()
    images: Dict[str, bytes] = {}
    e = html.escape
    title = title or f"{p.name} · data analytics report"

    def num(v):
        try:
            float(str(v).replace(",", "").rstrip("%"))
            return True
        except ValueError:
            return False

    def table(cols, rows):
        h = "".join(f"<th>{e(str(c))}</th>" for c in cols)
        b = "".join("<tr>" + "".join(f"<td class='{'n' if num(v) else ''}'>{e(str(v))}</td>" for v in r) + "</tr>" for r in rows)
        return f"<table width='100%' cellspacing='0' cellpadding='4'><tr>{h}</tr>{b}</table>"

    out = [f"<html><head><meta charset='utf-8'><title>{e(title)}</title><style>{_CSS}</style></head><body>",
           f"<h1>{e(title)}</h1><p class='muted'>{e(p.client_name or '')}{' · ' if p.client_name else ''}{e(p.name)}<br>"
           f"Prepared by {e(author or 'CaatMaster')} · {datetime.now():%d %B %Y, %H:%M}</p>"]

    if "overview" in include:
        out.append("<h2>Engagement overview</h2>")
        out.append(table(["Item", "Value"], [["Project", p.name], ["Client", p.client_name or "—"],
                                            ["Engagement", p.engagement_type or ""], ["Phase", (p.phase or "").title()],
                                            ["Datasets", len(p.datasets)],
                                            ["Last modified", str(p.metadata.get("last_modified", ""))[:16].replace("T", " ")]]))
        if p.parameters:
            out.append("<h3>Parameters</h3>" + table(["Parameter", "Value"], [[k, f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else v]
                                                                            for k, v in p.parameters.items()]))
    if "datasets" in include:
        out.append("<h2>Datasets and sources</h2>")
        comp = [[d.name, report_data.completeness(d)] for d in p.list_datasets() if report_data.completeness(d)]
        if comp:
            out.append("<h3>Completeness of imported data</h3>" + table(["Dataset", "Completeness"], comp))
        rows = []
        for d in p.list_datasets():
            try:
                df = d.get_current_dataframe()
                r, c = f"{df.height:,}", df.width
            except Exception:
                r, c = "—", "—"
            src = (Path(d.source_file_path).name if d.source_file_path else
                   (d.source_operation or "created in CaatMaster"))
            rows.append([d.name, src, r, c, len(d.transformation_pipeline.steps) if d.transformation_pipeline else 0])
        out.append(table(["Dataset", "Source", "Rows", "Columns", "Steps"], rows))
    if "trail" in include:
        out.append("<h2>Audit trail</h2><p class='muted'>Every transformation is replayable from the source data.</p>")
        for d in p.list_datasets():
            steps = d.transformation_pipeline.steps if d.transformation_pipeline else []
            if not steps:
                continue
            out.append(f"<h3>{e(d.name)}</h3>")
            out.append(table(["#", "Step", "Detail", "When"],
                             [[i + 1, reg.get(s.operation_id, {}).get("display_name", s.operation_id)
                               + ("" if getattr(s, "enabled", True) else " (disabled)"),
                               describe_step(s.operation_id, s.params),
                               s.timestamp.strftime("%d %b %Y %H:%M") if getattr(s, "timestamp", None) else ""]
                              for i, s in enumerate(steps)]))
    if "tests" in include:
        reps = test_reports(p)
        checks = [(d.name, c) for d in p.list_datasets() for c in report_data.step_checks(d)]
        out.append("<h2>Test results</h2>" + ("" if reps or checks else "<p class='muted'>No tests have been run.</p>"))
        if checks:
            failed = sum(1 for _, c in checks if not c["passed"])
            out.append(f"<h3>Checks <span class='muted'>· {len(checks)} run, {failed} not met</span></h3>"
                       "<p class='muted'>Each whole-dataset conclusion a test reached: the trial balance balances, "
                       "the sample supports the balance, the statements agree, and so on.</p>")
            out.append(table(["Dataset", "Step", "Test", "Check", "Result", "Detail"],
                             [[dn, c["step"] or "made it", c["operation"], c["name"], "met" if c["passed"] else "NOT met",
                               c["detail"]] for dn, c in checks]))
        for i, r in enumerate(reps):
            out.append(f"<h3>{e(r['title'])} <span class='muted'>· {e(r['dataset'])}, step {r['step']}</span></h3>")
            if r.get("verdict"):
                v = r["verdict"].lower()
                cls = "bad" if ("non" in v or "investigate" in v) else "warn" if "marginal" in v else ""
                out.append(f"<p class='verdict {cls}'>{e(r['verdict'])}</p>")
            out.append(table(["Measure", "Value"], [[s["k"], s["v"]] for s in r["summary"] if "verdict" not in s["k"].lower()]))
            if r.get("chart"):
                key = f"img_test_{i}"
                images[key] = chart_render.benford_png(r["chart"], colors)
                out.append(f"<p><img src='{key}' width='640'></p>")
            for t in r["tables"]:
                out.append(f"<p><b>{e(t['name'])}</b>{' (first 20 rows)' if len(t['rows']) > 20 else ''}</p>" + table(t["columns"], t["rows"][:20]))
            for n in r["notes"]:
                out.append(f"<p class='muted'>{e(n)}</p>")
    if "findings" in include:
        fs = project_findings(p)
        out.append("<h2>Findings</h2>" + ("" if fs else "<p class='muted'>No rows were flagged.</p>"))
        if fs:
            out.append(table(["Flag", "Dataset", "Flagged rows", "Of", "Share"],
                             [[f.get("label") or f["column"].replace("_", " "), f["dataset"], f"{f['count']:,}", f"{f['total']:,}",
                               f"{f['share'] * 100:.1f}%"] for f in fs]))
    if "register" in include and getattr(p, "findings_register", None):
        from caatmaster.core import findings_register as fr
        rr = fr.rows(p)
        out.append("<h2>Findings register</h2><p class='muted'>Each finding carried across runs, with the owner, "
                   "management's response and status.</p>")
        out.append(table(["Finding", "Dataset", "Severity", "Status", "Owner", "Due", "Management response", "Last seen"],
                         [[r["finding"], r["dataset"], r["severity"] or "—", r["status"] + (" (overdue)" if r["overdue"] else ""),
                           r["owner"] or "—", r["due"] or "—", r["response"] or "—",
                           f"{r['last_seen']}" + ("" if r["raised_now"] else " (not raised now)")] for r in rr]))
        tcwg = [r for r in rr if r["communicate"]]
        if tcwg:
            out.append("<h3>Deficiencies to communicate to those charged with governance (ISA 265)</h3>")
            out.append(table(["Deficiency", "Severity", "Management response", "Status"],
                             [[r["finding"], r["severity"] or "—", r["response"] or "—", r["status"]] for r in tcwg]))
    if "charts" in include:
        charts = p.metadata.get("charts", [])
        if charts:
            out.append("<h2>Charts</h2>")
        for i, c in enumerate(charts):
            try:
                key = f"img_chart_{i}"
                if chart_png is not None:
                    images[key] = chart_png(c)
                else:
                    ds = p.datasets.get(c.get("datasetId", "")) or next(
                        (d for d in p.list_datasets() if d.name == c.get("dataset")), None)
                    if ds is None:
                        raise ValueError("dataset no longer exists")
                    images[key] = chart_render.render_png(c["type"], c["params"], ds.get_current_dataframe(),
                                                          (8.0, 4.2), c.get("title", ""), colors)
                out.append(f"<h3>{e(c.get('title') or c['type'].title())} <span class='muted'>· {e(c.get('dataset', ''))}</span></h3>"
                           f"<p><img src='{key}' width='640'></p>")
            except Exception as ex:
                out.append(f"<p class='muted'>Chart unavailable: {e(str(ex))}</p>")
    out.append("<p class='muted' style='margin-top:32px'>Generated by CaatMaster.</p></body></html>")
    doc = "".join(out)
    if embed_images:
        for k, data in images.items():
            doc = doc.replace(f"src='{k}'", f"src='data:image/png;base64,{base64.b64encode(data).decode()}'")
    return doc, images


def write_workbook(project, path: str) -> str:
    """Audit trail, each test's summary and first two tables, and findings."""
    import xlsxwriter
    reg = _registry()
    if not path.lower().endswith(".xlsx"):
        path += ".xlsx"
    sheets: Dict[str, pl.DataFrame] = {}
    trail = []
    for d in project.list_datasets():
        for i, s in enumerate(d.transformation_pipeline.steps if d.transformation_pipeline else []):
            trail.append({"Dataset": d.name, "Step": i + 1,
                          "Operation": reg.get(s.operation_id, {}).get("display_name", s.operation_id),
                          "Detail": describe_step(s.operation_id, s.params), "Enabled": bool(getattr(s, "enabled", True))})
    sheets["Audit trail"] = pl.DataFrame(trail) if trail else pl.DataFrame({"Dataset": []})
    used = set(sheets)
    for r in test_reports(project):
        base = f"{r['dataset'][:12]} s{r['step']}"
        name = f"{base} summary"[:31]
        sheets[name] = pl.DataFrame({"Measure": [s["k"] for s in r["summary"]], "Value": [str(s["v"]) for s in r["summary"]]})
        for j, t in enumerate(r["tables"][:2]):
            tn = f"{base} t{j + 1}"[:31]
            if tn in used:
                continue
            used.add(tn)
            sheets[tn] = (pl.DataFrame([dict(zip(t["columns"], row)) for row in t["rows"]]) if t["rows"]
                          else pl.DataFrame({c: [] for c in t["columns"]}))
    fs = project_findings(project)
    sheets["Findings"] = (pl.DataFrame([{"dataset": x["dataset"], "finding": x.get("label") or x["column"],
                                         "count": x["count"], "total": x["total"], "detail": x.get("detail", "")} for x in fs])
                          if fs else pl.DataFrame({"dataset": []}))
    checks = [{"dataset": d.name, "step": c["step"], "test": c["operation"], "check": c["name"],
               "result": "met" if c["passed"] else "NOT met", "detail": c["detail"]}
              for d in project.list_datasets() for c in report_data.step_checks(d)]
    if checks:
        sheets["Checks"] = pl.DataFrame(checks)
    if getattr(project, "findings_register", None):
        from caatmaster.core import findings_register as fr
        sheets["Findings register"] = pl.DataFrame(fr.rows(project))
    with xlsxwriter.Workbook(path) as wb:
        for name, df in sheets.items():
            df.write_excel(wb, worksheet=name, autofit=True)
    return path
