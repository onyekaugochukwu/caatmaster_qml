"""One AI-assistant turn, independent of any UI toolkit.

The model first decides what the message calls for (answer, read-only
query, operation, chart, dataset, help); this module runs that decision
against the real data and returns a plain dict the UI renders. Operations
and dataset creation are only ever *proposed* here: applying them is the
UI's job, after the auditor approves.

Mirrors the flow in gui/main_window.py (_on_ai_message) so the desktop UIs
behave the same.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import polars as pl


def summarize_dataset(name: str, df: Optional[pl.DataFrame], is_active: bool, max_columns: int = 15) -> str:
    """Real, computed per-column summary of one dataset for the AI context."""
    marker = " [CURRENTLY ACTIVE]" if is_active else ""
    if df is None:
        return f"- {name}{marker}: (no data loaded)"
    lines = [f"- {name}{marker}: {len(df):,} rows, {len(df.columns)} columns"]
    for col in df.columns[:max_columns]:
        s = df[col]
        nulls = s.null_count()
        if s.dtype.is_numeric():
            nn = s.drop_nulls()
            if len(nn):
                lines.append(f"    {col} ({s.dtype}): nulls={nulls}, min={nn.min()}, max={nn.max()}, "
                             f"mean={round(float(nn.mean()), 2)}, sum={round(float(nn.sum()), 2)}")
            else:
                lines.append(f"    {col} ({s.dtype}): all null")
        else:
            lines.append(f"    {col} ({s.dtype}): nulls={nulls}, unique={s.n_unique()}")
    if len(df.columns) > max_columns:
        lines.append(f"    ... and {len(df.columns) - max_columns} more columns (not shown)")
    return "\n".join(lines)


def build_context(history: List[str], project_name: str, client_name: str,
                  datasets: Dict[str, pl.DataFrame], active_name: str, table_names: List[str],
                  attachments: str = "") -> str:
    parts: List[str] = []
    if history:
        parts += ["Recent conversation (most recent last):", *history, ""]
    if project_name:
        parts.append(f"Project: {project_name}")
        if client_name:
            parts.append(f"Client: {client_name}")
    if datasets:
        parts.append(f"\nAll datasets in this project ({len(datasets)}):")
        for name, df in datasets.items():
            parts.append(summarize_dataset(name, df, name == active_name))
        parts.append(
            "\nThe figures above (rows, nulls, min/max/mean/sum) are real, computed from the complete data "
            "for each dataset. If asked something these stats don't cover (e.g. an exact filtered count, a "
            "join across datasets, a computation not shown above), you may request a single read-only SQL "
            "SELECT query instead of guessing — it will be run for you against the complete real data. "
            "Query these exact table names: " + (", ".join(f'"{t}"' for t in table_names) or "(none registered)"))
    if attachments:
        parts.append(attachments)
    return "\n".join(parts) if parts else "No project or dataset loaded."


async def run_turn(ai_manager, agent_chat, context: str, message: str,
                   active_df: Optional[pl.DataFrame], datasets_by_name: Dict[str, pl.DataFrame],
                   tables: Dict[str, pl.DataFrame]) -> Dict[str, Any]:
    """Returns one of:
      {"kind": "answer", "text"}
      {"kind": "operation", "text", "operation_id", "params"}            (needs approval)
      {"kind": "dataset", "text", "sql", "name", "result": DataFrame}    (needs approval)
      {"kind": "chart", "text", "image": bytes, "dataset"}
    """
    from caatmaster.services.ai_service import (AGENT_CHART_TYPES, build_chart_menu, build_operations_menu,
                                     search_app_reference, validate_chart_params, validate_operation_params)
    from caatmaster.services.sql_query_service import SQLQueryService, format_result_for_ai, is_safe_readonly_select

    ops_menu = build_operations_menu(active_df) if active_df is not None else ""
    chart_menu = build_chart_menu(datasets_by_name) if datasets_by_name else ""

    def answer(text):
        return {"kind": "answer", "text": text}

    try:
        decision = await agent_chat.decide(context, message, ops_menu, chart_menu)
    except Exception:
        # Not every provider follows a structured-output instruction reliably:
        # fall back to a plain answer rather than failing the turn.
        r = await ai_manager.complete(prompt=f"{context}\n\nUser Question: {message}", task_type="general",
                                      temperature=0.3)
        return answer(r.content)

    kind = decision.get("type")
    reason = decision.get("reason", "")

    if kind == "operation":
        op = decision.get("operation_id", "")
        params = decision.get("params", {}) or {}
        if active_df is None:
            return answer(await agent_chat.answer_after_rejected_operation(context, message, op,
                                                                           "No dataset is currently active."))
        ok, why = validate_operation_params(op, params, active_df)
        if not ok:
            return answer(await agent_chat.answer_after_rejected_operation(context, message, op, why))
        return {"kind": "operation", "text": reason or f"I'd like to run '{op}'. Review the proposed change.",
                "operation_id": op, "params": params}

    if kind == "chart":
        chart_type = decision.get("chart_type", "")
        params = decision.get("params", {}) or {}
        ds_name = decision.get("dataset", "")
        df = datasets_by_name.get(ds_name) if ds_name else None
        if df is None:
            df = active_df
        if df is None:
            why = f"Dataset '{ds_name}' was not found in this project." if ds_name else "No dataset is available to chart."
            return answer(await agent_chat.answer_after_rejected_chart(context, message, chart_type, why))
        ok, why = validate_chart_params(chart_type, params, df)
        if not ok:
            return answer(await agent_chat.answer_after_rejected_chart(context, message, chart_type, why))
        from caatmaster.services.visualization_service import VisualizationService
        try:
            viz = VisualizationService()
            call = dict(params)
            call.setdefault("figsize", (7.2, 4.2))
            fig = getattr(viz, AGENT_CHART_TYPES[chart_type]["method"])(df, **call)
            image = viz.get_figure_as_image(fig)
        except Exception as e:
            return answer(await agent_chat.answer_after_rejected_chart(context, message, chart_type,
                                                                       f"Chart failed to render: {e}"))
        return {"kind": "chart", "text": reason or f"Here's a {chart_type} chart.", "image": image,
                "dataset": ds_name}

    if kind in ("dataset", "query"):
        sql = decision.get("sql", "")
        safe, why = is_safe_readonly_select(sql)
        reject = agent_chat.answer_after_rejected_dataset if kind == "dataset" else agent_chat.answer_after_rejected_query
        if not safe:
            return answer(await reject(context, message, sql, why))
        svc = SQLQueryService()
        for t, df in tables.items():
            svc.register_dataframe(t, df)
        try:
            result = svc.execute_query(sql)
        except Exception as e:
            return answer(await reject(context, message, sql, f"Query failed to run: {e}"))
        if kind == "dataset":
            name = decision.get("name", "AI Dataset")
            return {"kind": "dataset", "text": reason or f"I'd like to create a dataset '{name}' from this query. Review it first.",
                    "sql": sql, "name": name, "result": result}
        text = await agent_chat.answer_with_query_result(context, message, sql, format_result_for_ai(result))
        return {"kind": "answer", "text": text, "sql": sql}

    if kind == "help":
        topic = decision.get("topic", message)
        return answer(await agent_chat.answer_with_help_result(context, message, topic, search_app_reference(topic)))

    return answer(decision.get("answer", ""))
