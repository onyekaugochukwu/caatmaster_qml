"""Audit sample evaluation (ISA 530), matched to how the sample was drawn.

Monetary unit sampling (MUS), for tests of details:
    The sampling interval J = population book value / sample size. Items
    whose book value is at least J are in the top stratum: every one was
    selected, so their misstatements are actual, not projected. For the
    other items, a misstatement is projected as its tainting
    t = (book - audited) / book times J.
    Upper misstatement limit (overstatement) =
        basic precision            J x RF(0)
      + projected misstatements, each weighted by its incremental factor
        RF(k) - RF(k-1), ranked by tainting, largest first
      + top-stratum misstatements (actual).
    RF(k) is the Poisson upper confidence factor for k misstatements,
    0.5 x chi-square(confidence; 2(k+1)): 3.00, 4.75, 6.30... at 95%.
    Understatements are evaluated the same way, separately. The sample
    supports the balance when the upper limit is within tolerable
    misstatement.

Attribute sampling, for tests of controls:
    Sample deviation rate k / n, and the upper deviation limit at the
    chosen confidence: the one-sided Clopper-Pearson (exact binomial)
    bound, Beta(confidence; k + 1, n - k). The control is relied on when
    the upper deviation limit is within the tolerable deviation rate.

Classical variables sampling (mean per unit, difference, ratio) stays in
sampling_evaluation.py; it assumes each item had an equal chance of
selection, so it refuses a monetary-unit sample.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import polars as pl
from scipy import stats


def poisson_factor(k: int, confidence_pct: float) -> float:
    """Upper confidence factor for k occurrences under a Poisson model."""
    if not 50 <= confidence_pct < 100:
        raise ValueError("Confidence must be between 50% and 100% (e.g. 95)")
    return 0.5 * stats.chi2.ppf(confidence_pct / 100.0, 2 * (k + 1))


def upper_deviation_limit(deviations: int, sample_size: int, confidence_pct: float) -> float:
    """One-sided exact (Clopper-Pearson) upper bound on the deviation rate."""
    if sample_size <= 0:
        raise ValueError("Sample size must be positive")
    if deviations >= sample_size:
        return 1.0
    return float(stats.beta.ppf(confidence_pct / 100.0, deviations + 1, sample_size - deviations))


def attribute_sample_size(tolerable_rate_pct: float, confidence_pct: float, expected_deviations: int = 0,
                          max_n: int = 5000) -> int:
    """Smallest sample in which `expected_deviations` deviations would still
    leave the upper deviation limit within the tolerable rate."""
    target = tolerable_rate_pct / 100.0
    for n in range(expected_deviations + 1, max_n + 1):
        if upper_deviation_limit(expected_deviations, n, confidence_pct) <= target:
            return n
    raise ValueError("No sample size up to %d supports that conclusion; raise the tolerable rate" % max_n)


def _mus_side(projected: List[Dict[str, Any]], interval: float, confidence: float) -> Dict[str, Any]:
    """Upper limit for one direction (overstatement or understatement)."""
    ranked = sorted(projected, key=lambda m: m["tainting"], reverse=True)
    basic = interval * poisson_factor(0, confidence)
    total_projected = sum(m["projected"] for m in ranked)
    weighted = 0.0
    for k, m in enumerate(ranked, start=1):
        weighted += m["projected"] * (poisson_factor(k, confidence) - poisson_factor(k - 1, confidence))
    return {"basic_precision": basic, "projected_misstatement": total_projected,
            "incremental_allowance": weighted - total_projected, "upper_limit_before_top_stratum": basic + weighted,
            "misstatements": len(ranked)}


def evaluate_mus(df: pl.DataFrame, book_column: str, audited_column: str, population_book_value: float,
                 sample_size: Optional[int] = None, confidence_pct: float = 95.0,
                 tolerable_misstatement: Optional[float] = None,
                 metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Evaluate a monetary-unit sample. df holds the sampled items (one row
    each). sample_size is the number of selections the interval was based
    on (defaults to the rows given)."""
    for c in (book_column, audited_column):
        if c not in df.columns:
            raise ValueError(f"MUS evaluation: column '{c}' isn't in the sample")
    if not population_book_value or population_book_value <= 0:
        raise ValueError("MUS evaluation: give the population's total book value (positive)")
    n = int(sample_size or df.height)
    if n <= 0:
        raise ValueError("MUS evaluation: the sample is empty")
    interval = float(population_book_value) / n
    book = df[book_column].cast(pl.Float64)
    audited = df[audited_column].cast(pl.Float64)
    if book.null_count() or audited.null_count():
        raise ValueError("MUS evaluation: every sampled item needs both a book and an audited value")
    if (book <= 0).any():
        raise ValueError("MUS evaluation: book values must be positive (sample debits and credits separately)")
    misstatement = book - audited
    top = book >= interval
    tainting = pl.Series([0.0 if t else m / b for m, b, t in zip(misstatement, book, top)])
    projected = pl.Series([m if t else tv * interval for m, t, tv in zip(misstatement, top, tainting)])

    over = [{"tainting": float(tv), "projected": float(pv)} for tv, pv, t, m in zip(tainting, projected, top, misstatement)
            if not t and m > 0]
    under = [{"tainting": float(-tv), "projected": float(-pv)} for tv, pv, t, m in zip(tainting, projected, top, misstatement)
             if not t and m < 0]
    top_over = float(sum(m for m, t in zip(misstatement, top) if t and m > 0))
    top_under = float(-sum(m for m, t in zip(misstatement, top) if t and m < 0))
    o = _mus_side(over, interval, confidence_pct)
    u = _mus_side(under, interval, confidence_pct)
    uml_over = o["upper_limit_before_top_stratum"] + top_over
    uml_under = u["upper_limit_before_top_stratum"] + top_under

    out = df.with_columns(
        misstatement.round(2).alias("mus_misstatement"),
        top.alias("mus_top_stratum"),
        tainting.round(4).alias("mus_tainting"),
        projected.round(2).alias("mus_projected_misstatement"),
        (misstatement != 0).alias("mus_misstatement_flag"),
    )
    if metrics_sink is not None:
        summary = {
            "method": "monetary unit sampling", "confidence_pct": confidence_pct, "sample_size": n,
            "population_book_value": float(population_book_value), "sampling_interval": interval,
            "top_stratum_items": int(top.sum()),
            "overstatement": {**o, "top_stratum_misstatement": top_over, "upper_misstatement_limit": uml_over},
            "understatement": {**u, "top_stratum_misstatement": top_under, "upper_misstatement_limit": uml_under},
            "projected_misstatement_net": o["projected_misstatement"] + top_over - u["projected_misstatement"] - top_under,
        }
        metrics_sink["sample_evaluation"] = summary
        if tolerable_misstatement is not None:
            tm = float(tolerable_misstatement)
            metrics_sink["checks"] = [
                {"name": "Upper limit for overstatement within tolerable misstatement",
                 "passed": bool(uml_over <= tm),
                 "detail": f"upper limit {uml_over:,.2f} (projected {o['projected_misstatement'] + top_over:,.2f}, "
                           f"basic precision {o['basic_precision']:,.2f}, allowance {o['incremental_allowance']:,.2f}) "
                           f"against tolerable {tm:,.2f} at {confidence_pct:g}% confidence"},
                {"name": "Upper limit for understatement within tolerable misstatement",
                 "passed": bool(uml_under <= tm),
                 "detail": f"upper limit {uml_under:,.2f} against tolerable {tm:,.2f}"},
            ]
    return out


def evaluate_attributes(df: pl.DataFrame, deviation_column: str, confidence_pct: float = 95.0,
                        tolerable_rate_pct: Optional[float] = None, population_size: Optional[int] = None,
                        metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Evaluate a test of controls: one row per sampled item, and a column
    that is true where the control did not operate (a deviation)."""
    if deviation_column not in df.columns:
        raise ValueError(f"Attribute evaluation: column '{deviation_column}' isn't in the sample")
    col = df[deviation_column]
    if col.dtype != pl.Boolean:
        low = col.cast(pl.Utf8).str.strip_chars().str.to_lowercase()
        mapped = low.replace_strict({"true": True, "yes": True, "y": True, "1": True, "deviation": True, "exception": True,
                                     "false": False, "no": False, "n": False, "0": False, "ok": False, "pass": False},
                                    default=None, return_dtype=pl.Boolean)
        if mapped.null_count() > col.null_count():
            bad = low.filter(mapped.is_null() & low.is_not_null()).head(3).to_list()
            raise ValueError(f"Attribute evaluation: deviation column must say yes/no or true/false, got {bad}")
        col = mapped
    if col.null_count():
        raise ValueError("Attribute evaluation: every sampled item needs a result (deviation yes or no)")
    n, k = df.height, int(col.sum())
    if n == 0:
        raise ValueError("Attribute evaluation: the sample is empty")
    udl = upper_deviation_limit(k, n, confidence_pct)
    out = df.with_columns(col.alias("attribute_deviation_flag"))
    if metrics_sink is not None:
        summary = {"method": "attribute sampling", "confidence_pct": confidence_pct, "sample_size": n,
                   "deviations": k, "sample_deviation_rate_pct": 100.0 * k / n,
                   "upper_deviation_limit_pct": 100.0 * udl, "population_size": population_size}
        if tolerable_rate_pct is not None:
            try:
                summary["sample_size_for_zero_deviations"] = attribute_sample_size(tolerable_rate_pct, confidence_pct, 0)
            except ValueError:
                pass
            metrics_sink["checks"] = [{
                "name": "Upper deviation limit within the tolerable deviation rate",
                "passed": bool(100.0 * udl <= tolerable_rate_pct),
                "detail": f"{k} deviation{'s' if k != 1 else ''} in {n}: upper limit {100 * udl:.1f}% "
                          f"against tolerable {tolerable_rate_pct:g}% at {confidence_pct:g}% confidence"}]
        metrics_sink["sample_evaluation"] = summary
    return out


def evaluate_classical(df: pl.DataFrame, book_column: str, audited_column: str, population_size: int,
                       population_book_total: float, selection_method: str, method: str = "difference",
                       confidence_pct: float = 95.0, tolerable_misstatement: Optional[float] = None,
                       metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Classical variables evaluation; refuses samples it doesn't fit."""
    if selection_method == "monetary_unit":
        raise ValueError("A monetary-unit sample must be evaluated with MUS evaluation: classical variables "
                         "sampling assumes every item had the same chance of selection")
    if selection_method not in ("random", "systematic", "stratified"):
        raise ValueError("Classical variables evaluation needs a random, systematic or stratified sample")
    from caatmaster.services.sampling_evaluation import evaluate_sample
    res = evaluate_sample(df, book_column, audited_column, population_size, population_book_total,
                          confidence_level=confidence_pct, method=method)
    out = df.with_columns((df[book_column].cast(pl.Float64) - df[audited_column].cast(pl.Float64)).alias("cvs_misstatement"))
    if metrics_sink is not None:
        metrics_sink["sample_evaluation"] = {**res, "selection_method": selection_method}
        if tolerable_misstatement is not None:
            worst = abs(res["projected_misstatement"]) + res["precision"]
            metrics_sink["checks"] = [{
                "name": "Projected misstatement plus precision within tolerable misstatement",
                "passed": bool(worst <= float(tolerable_misstatement)),
                "detail": f"projected {res['projected_misstatement']:,.2f} \u00b1 {res['precision']:,.2f} "
                          f"against tolerable {float(tolerable_misstatement):,.2f}"}]
    return out
