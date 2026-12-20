"""Substantive analytical procedures (ISA 520) and materiality (ISA 320).

Both are deterministic: the auditor picks the expectation method, the
threshold and the materiality percentages; the engine does the arithmetic,
records the basis and flags what needs following up.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import polars as pl

METHODS = ("prior_year", "budget", "average", "trend")


def analytical_expectation(
    df: pl.DataFrame,
    actual_column: str,
    method: str,
    comparison_columns: List[str],
    threshold_amount: Optional[float] = None,
    threshold_pct: Optional[float] = None,
    adjustment_pct: float = 0.0,
    account_column: Optional[str] = None,
    metrics_sink: Optional[Dict[str, Any]] = None,
) -> pl.DataFrame:
    """Build an expectation for each row, compare it with the actual amount
    and flag differences above the threshold.

    method
      prior_year / budget  the first comparison column
      average              the mean of the comparison columns
      trend                least-squares line through the comparison columns
                           (oldest first), extended one period
    adjustment_pct   applied to the expectation, e.g. 4 for known 4% price rises
    threshold        the difference acceptable without further investigation.
                     Give an amount (it can be {{performance_materiality}}), a
                     percentage of the expectation, or both: with both, the
                     smaller is used.

    Columns added: ap_expectation, ap_difference (actual - expected),
    ap_difference_pct, ap_threshold, ap_exceeds_threshold.
    """
    if method not in METHODS:
        raise ValueError(f"Analytical procedures: method must be one of {', '.join(METHODS)}, got {method!r}")
    cols = [c for c in (comparison_columns or []) if c]
    if not cols:
        raise ValueError("Analytical procedures: choose the column(s) the expectation is built from")
    if method in ("prior_year", "budget") and len(cols) != 1:
        raise ValueError(f"Analytical procedures: {method.replace('_', ' ')} uses one comparison column, got {len(cols)}")
    if method == "trend" and len(cols) < 2:
        raise ValueError("Analytical procedures: a trend needs at least two prior periods")
    if threshold_amount in ("", None) and threshold_pct in ("", None):
        raise ValueError("Analytical procedures: set a threshold, as an amount, a percentage or both")
    for c in [actual_column] + cols:
        if c not in df.columns:
            raise ValueError(f"Analytical procedures: column {c!r} isn't in the data")

    num = lambda c: pl.col(c).cast(pl.Float64, strict=False)
    if method in ("prior_year", "budget"):
        exp = num(cols[0])
    elif method == "average":
        exp = pl.mean_horizontal([num(c) for c in cols])
    else:
        # Fitted value at x = n for points x = 0..n-1 (ordinary least squares).
        n = len(cols)
        xbar = (n - 1) / 2.0
        sxx = sum((i - xbar) ** 2 for i in range(n))
        ybar = pl.mean_horizontal([num(c) for c in cols])
        slope = pl.sum_horizontal([num(c) * ((i - xbar) / sxx) for i, c in enumerate(cols)])
        exp = ybar + slope * (n - xbar)
    exp = exp * (1.0 + float(adjustment_pct or 0) / 100.0)

    amt = float(threshold_amount) if threshold_amount not in ("", None) else None
    pct = float(threshold_pct) if threshold_pct not in ("", None) else None
    if (amt is not None and amt < 0) or (pct is not None and pct < 0):
        raise ValueError("Analytical procedures: thresholds can't be negative")
    pct_thr = (pl.col("ap_expectation").abs() * (pct / 100.0)) if pct is not None else None
    if amt is not None and pct_thr is not None:
        thr = pl.min_horizontal(pl.lit(amt), pct_thr)
    elif amt is not None:
        thr = pl.lit(amt)
    else:
        thr = pct_thr

    out = df.with_columns(exp.round(2).alias("ap_expectation"))
    out = out.with_columns((num(actual_column) - pl.col("ap_expectation")).round(2).alias("ap_difference"))
    out = out.with_columns(
        pl.when(pl.col("ap_expectation") != 0)
        .then((pl.col("ap_difference") / pl.col("ap_expectation").abs() * 100).round(2))
        .otherwise(None).alias("ap_difference_pct"),
        thr.cast(pl.Float64).round(2).alias("ap_threshold"),
    )
    out = out.with_columns(
        (pl.col("ap_difference").abs() > pl.col("ap_threshold")).fill_null(False).alias("ap_exceeds_threshold")
    )

    if metrics_sink is not None:
        flagged = out.filter(pl.col("ap_exceeds_threshold"))
        basis = {"prior_year": f"prior year ({cols[0]})", "budget": f"budget ({cols[0]})",
                 "average": f"average of {', '.join(cols)}", "trend": f"trend through {', '.join(cols)}"}[method]
        if adjustment_pct:
            basis += f", adjusted by {float(adjustment_pct):g}%"
        thr_txt = " or ".join(t for t in (
            f"{amt:,.2f}" if amt is not None else "", f"{pct:g}% of the expectation" if pct is not None else "") if t)
        metrics_sink["analytical"] = {
            "expectation": basis,
            "threshold": thr_txt + (", whichever is smaller" if amt is not None and pct is not None else ""),
            "rows": out.height,
            "exceeding": flagged.height,
            "unexplained_difference": round(float(flagged["ap_difference"].sum() or 0), 2),
            "accounts": flagged[account_column].cast(pl.Utf8).to_list()[:50]
            if account_column and account_column in out.columns else [],
        }
        metrics_sink.setdefault("checks", []).append({
            "name": f"Differences within threshold ({basis})",
            "passed": bool(flagged.height == 0),
            "detail": f"{flagged.height} of {out.height} rows differ from the expectation by more than the threshold",
        })
    return out


# ---------------------------------------------------------------- materiality
# Common benchmark percentage ranges. They are a sense check, not a rule:
# a percentage outside its range is accepted and shown with a note.
BENCHMARKS: Dict[str, Dict[str, Any]] = {
    "profit_before_tax": {"label": "Profit before tax", "range": (3.0, 10.0), "default": 5.0},
    "revenue": {"label": "Revenue", "range": (0.5, 2.0), "default": 1.0},
    "total_assets": {"label": "Total assets", "range": (0.5, 2.0), "default": 1.0},
    "total_expenses": {"label": "Total expenses", "range": (0.5, 2.0), "default": 1.0},
    "equity": {"label": "Equity", "range": (1.0, 5.0), "default": 2.0},
    "gross_profit": {"label": "Gross profit", "range": (1.0, 5.0), "default": 2.0},
}


def compute_materiality(
    benchmark: str,
    benchmark_amount: float,
    materiality_pct: Optional[float] = None,
    performance_pct: float = 75.0,
    trivial_pct: float = 5.0,
    rounding: float = 0.0,
) -> Dict[str, Any]:
    """Overall materiality, performance materiality and the clearly-trivial
    threshold from a benchmark. Returns the values, the basis text and any
    notes; the caller stores them as project parameters (materiality,
    performance_materiality, clearly_trivial) so tests can use
    {{performance_materiality}}.

    performance_pct  % of overall materiality (typically 50-75)
    trivial_pct      % of overall materiality (typically 3-5)
    rounding         round overall materiality down to a multiple of this
    """
    if benchmark not in BENCHMARKS:
        raise ValueError(f"Materiality: benchmark must be one of {', '.join(BENCHMARKS)}, got {benchmark!r}")
    b = BENCHMARKS[benchmark]
    try:
        amount = abs(float(benchmark_amount))
    except (TypeError, ValueError):
        raise ValueError(f"Materiality: the {b['label'].lower()} amount must be a number, got {benchmark_amount!r}")
    if amount == 0:
        raise ValueError(f"Materiality: the {b['label'].lower()} amount is zero; choose another benchmark")
    pct = b["default"] if materiality_pct in (None, "") else float(materiality_pct)
    if not 0 < pct <= 100 or not 0 < float(performance_pct) <= 100 or not 0 < float(trivial_pct) <= 100:
        raise ValueError("Materiality: percentages must be above 0 and at most 100")
    overall = amount * pct / 100.0
    if rounding and rounding > 0:
        overall = max(rounding, (overall // rounding) * rounding)
    performance = overall * float(performance_pct) / 100.0
    trivial = overall * float(trivial_pct) / 100.0
    notes = []
    lo, hi = b["range"]
    if not lo <= pct <= hi:
        notes.append(f"{pct:g}% is outside the usual {lo:g}-{hi:g}% for {b['label'].lower()}; record why")
    if not 50 <= float(performance_pct) <= 75:
        notes.append(f"Performance materiality at {float(performance_pct):g}% of overall is outside the usual 50-75%")
    if float(benchmark_amount) < 0 and benchmark == "profit_before_tax":
        notes.append("The entity made a loss; consider a revenue, expenses or assets benchmark")
    return {
        "materiality": round(overall, 2),
        "performance_materiality": round(performance, 2),
        "clearly_trivial": round(trivial, 2),
        "basis": f"{pct:g}% of {b['label'].lower()} {amount:,.2f}; performance {float(performance_pct):g}%; "
                 f"clearly trivial {float(trivial_pct):g}%",
        "notes": notes,
    }
