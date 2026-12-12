"""Thin adapter over the engine's services/report_data.py (shared with the
Excel add-in)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import polars as pl
from caatmaster.services import report_data
from caatmaster.services.report_data import build, has_report  # noqa: F401


def findings(project, active_id: str, active_frame: pl.DataFrame) -> List[Dict[str, Any]]:
    if not project:
        return []

    def frames():
        for d in project.list_datasets():
            try:
                df = active_frame if d.id == active_id else d.get_current_dataframe()
            except Exception:
                continue
            yield d.id, d.name, df, (d.transformation_pipeline.steps if d.transformation_pipeline else [])
    return report_data.import_findings(project.list_datasets()) + \
        report_data.drop_inherited(report_data.findings(frames()), project)
