"""
IFRS 9 Service for CAATmaster
Implements IFRS 9 Staging and Expected Credit Loss (ECL) logic.
"""
import polars as pl
from typing import Dict, List, Optional, Any
from datetime import datetime

class IFRS9Service:
    """Service for IFRS 9 staging and analysis"""

    def perform_staging(
        self,
        df: pl.DataFrame,
        mapping: Dict[str, str],
        thresholds: Dict[str, int] = None
    ) -> pl.DataFrame:
        """
        Perform IFRS 9 Staging based on Days Past Due (DPD) or other criteria.

        Args:
            df: Input DataFrame
            mapping: Column mapping
                     Required: 'dpd' (Days Past Due) OR ('payment_date', 'due_date')
                     Optional: 'exposure' (Outstanding Balance), 'pd' (Prob Default), 'lgd' (Loss Given Default)
            thresholds: Staging thresholds
                        {'stage2_threshold': 30, 'stage3_threshold': 90}

        Returns:
            DataFrame with 'ifrs9_stage', 'ifrs9_status', and optional 'ifrs9_ecl' columns
        """
        if thresholds is None:
            thresholds = {'stage2_threshold': 30, 'stage3_threshold': 90}
            
        stage2_thresh = thresholds.get('stage2_threshold', 30)
        stage3_thresh = thresholds.get('stage3_threshold', 90)

        # 1. Calculate DPD if not provided directly
        dpd_col = mapping.get('dpd')
        
        # Helper to get actual col name
        def get_col(key):
            return mapping.get(key)
            
        # Logic to determine DPD column to use
        calc_dpd_col = "ifrs9_calculated_dpd"
        
        if dpd_col and dpd_col in df.columns:
            # Use provided DPD column
            target_dpd_col = dpd_col
            expressions = []
        else:
            # Try to calculate from dates
            payment_date = get_col('payment_date') # Or "as_of_date" / "report_date"
            due_date = get_col('due_date')
            
            if payment_date and due_date and payment_date in df.columns and due_date in df.columns:
                # Calculate DPD
                # Assuming date columns. If string, might need parsing, but we assume ETL handled types or we try cast
                # DPD = (Payment Date - Due Date).days
                # If Payment Date is missing (unpaid), use today or report date? 
                # For simplicity, assume payment_date represents the "As Of" date for the report if the loan is open
                
                # Polars date arithmetic
                expressions = [
                    (pl.col(payment_date) - pl.col(due_date)).dt.total_days().fill_null(0).alias(calc_dpd_col)
                ]
                target_dpd_col = calc_dpd_col
            else:
                # Cannot proceed without DPD
                raise ValueError("IFRS 9 staging: map days past due, or both payment date and due date")

        # 2. Determine Stage
        # Stage 1: DPD <= 30 (Performing)
        # Stage 2: 30 < DPD <= 90 (Underperforming / SICR)
        # Stage 3: DPD > 90 (Non-Performing / Impaired)

        dpd_stage = (
            pl.when(pl.col(target_dpd_col) > stage3_thresh).then(3)
            .when(pl.col(target_dpd_col) > stage2_thresh).then(2)
            .otherwise(1)
        )

        # Optional: a Significant Increase in Credit Risk (SICR) trigger
        # based on relative PD deterioration since origination, not just
        # days-past-due - a loan can be a real IFRS 9 Stage 2 case (SICR)
        # while still current on payments. This can only ESCALATE a
        # Stage-1 loan to Stage 2; it never downgrades what the DPD test
        # already placed in Stage 3.
        pd_current_col = get_col('pd_current')
        pd_origination_col = get_col('pd_origination')
        sicr_multiplier = (thresholds or {}).get('sicr_pd_multiplier')
        has_sicr_pd_trigger = bool(
            pd_current_col and pd_origination_col and sicr_multiplier
            and pd_current_col in df.columns and pd_origination_col in df.columns
        )

        if has_sicr_pd_trigger:
            sicr_triggered = (pl.col(pd_current_col) / pl.col(pd_origination_col)) > sicr_multiplier
            final_stage = pl.when((dpd_stage == 1) & sicr_triggered).then(2).otherwise(dpd_stage)
        else:
            final_stage = dpd_stage

        stage_expr = final_stage.alias("ifrs9_stage")
        status_expr = (
            pl.when(final_stage == 3).then(pl.lit("Non-Performing"))
            .when(final_stage == 2).then(pl.lit("Underperforming"))
            .otherwise(pl.lit("Performing"))
            .alias("ifrs9_status")
        )

        expressions.append(stage_expr)
        expressions.append(status_expr)
        
        # 3. Expected credit loss, by stage (IFRS 9 5.5.3, 5.5.5).
        #    Stage 1: 12-month expected credit losses  -> 12-month PD
        #    Stage 2: lifetime expected credit losses  -> lifetime PD
        #    Stage 3: credit-impaired, lifetime losses -> PD of stage3_pd
        #             (default 1.0: default has occurred)
        # ECL = EAD x PD(stage) x LGD. Lifetime PD comes from a mapped column,
        # or is derived from the 12-month PD over the remaining term as
        # 1 - (1 - PD12)^years (a constant annual hazard). Stage 2 rows with
        # neither are an error, never a 12-month figure presented as lifetime.
        ead_col = get_col('exposure')
        pd_col = get_col('pd')
        lgd_col = get_col('lgd')
        df_staged = df.with_columns(expressions)
        if not (ead_col and pd_col and lgd_col):
            return df_staged

        stage3_pd = float((thresholds or {}).get('stage3_pd', 1.0))
        lifetime_col = get_col('lifetime_pd')
        term_col = get_col('remaining_term_years')
        has_stage2 = df_staged.select((pl.col("ifrs9_stage") == 2).any()).item()
        pd12 = pl.col(pd_col).cast(pl.Float64)
        if lifetime_col:
            lifetime = pl.col(lifetime_col).cast(pl.Float64)
            lifetime_note = "lifetime PD as mapped"
        elif term_col:
            lifetime = 1 - (1 - pd12) ** pl.col(term_col).cast(pl.Float64).clip(lower_bound=1.0)
            lifetime_note = "lifetime PD derived from 12-month PD over the remaining term"
        elif has_stage2:
            raise ValueError("IFRS 9: stage 2 exposures need lifetime expected credit losses. "
                             "Map a lifetime PD column, or the remaining term in years to derive it.")
        else:
            lifetime = pd12
            lifetime_note = ""

        pd_applied = (pl.when(pl.col("ifrs9_stage") == 3).then(pl.lit(stage3_pd))
                      .when(pl.col("ifrs9_stage") == 2).then(lifetime)
                      .otherwise(pd12)).clip(0.0, 1.0)
        basis = (pl.when(pl.col("ifrs9_stage") == 3).then(pl.lit("lifetime (credit-impaired)"))
                 .when(pl.col("ifrs9_stage") == 2).then(pl.lit("lifetime"))
                 .otherwise(pl.lit("12-month")))
        out = df_staged.with_columns(pd_applied.alias("ifrs9_pd_applied"), basis.alias("ifrs9_ecl_basis"))
        out = out.with_columns(
            (pl.col(ead_col).cast(pl.Float64) * pl.col("ifrs9_pd_applied") * pl.col(lgd_col).cast(pl.Float64))
            .alias("ifrs9_ecl_amount"))
        out = out.with_columns(
            pl.when(pl.col(ead_col) != 0).then(pl.col("ifrs9_ecl_amount") / pl.col(ead_col)).otherwise(None)
            .alias("ifrs9_coverage_ratio"))
        self.last_notes = [lifetime_note] if lifetime_note else []
        return out

    def provision_matrix(
        self,
        df: pl.DataFrame,
        mapping: Dict[str, str],
        buckets: List[Dict[str, Any]],
        reporting_date: Any = None,
        forward_looking_adjustment_pct: float = 0.0,
        booked_allowance: Optional[float] = None,
        tolerance_pct: float = 5.0,
        metrics_sink: Optional[Dict[str, Any]] = None,
    ) -> pl.DataFrame:
        """Simplified approach for trade receivables and contract assets
        (IFRS 9 5.5.15, B5.5.35): lifetime expected credit losses from a
        provision matrix of loss rates by days past due.

        mapping: 'amount' (required) and either 'dpd' or 'due_date' (with
            reporting_date). buckets: [{"label": "Current", "max_days": 0,
            "loss_rate_pct": 0.5}, {"label": "1-30", "max_days": 30, ...},
            ..., {"label": "Over 90", "max_days": None, "loss_rate_pct": 40}]
            in ascending order; the last has no upper limit. Loss rates are
            the entity's historical rates; forward_looking_adjustment_pct
            scales them (e.g. 10 = rates 10% higher for expected conditions).
        booked_allowance: management's allowance, compared with the
            computed total; a difference above tolerance_pct is a failed check.
        """
        amount_col = mapping.get('amount')
        dpd_col = mapping.get('dpd')
        due_col = mapping.get('due_date')
        if not amount_col or amount_col not in df.columns:
            raise ValueError("Provision matrix: map the receivable amount column")
        if not buckets:
            raise ValueError("Provision matrix: give the ageing buckets and their loss rates")
        if dpd_col and dpd_col in df.columns:
            dpd = pl.col(dpd_col).cast(pl.Float64)
        elif due_col and due_col in df.columns and reporting_date:
            rd = pl.lit(reporting_date).cast(pl.Date) if not isinstance(reporting_date, str) \
                else pl.lit(reporting_date).str.to_date()
            dpd = (rd - pl.col(due_col).cast(pl.Date)).dt.total_days().cast(pl.Float64)
        else:
            raise ValueError("Provision matrix: map days past due, or the due date with a reporting date")
        bks = list(buckets)
        for i, b in enumerate(bks):
            if b.get("loss_rate_pct") is None:
                raise ValueError(f"Provision matrix: bucket '{b.get('label', i + 1)}' has no loss rate")
            if i < len(bks) - 1 and b.get("max_days") is None:
                raise ValueError("Provision matrix: only the last bucket may have no upper limit")
        uppers = [b.get("max_days") for b in bks[:-1]]
        if any(uppers[i] >= uppers[i + 1] for i in range(len(uppers) - 1)):
            raise ValueError("Provision matrix: buckets must be in ascending order of days past due")
        factor = 1 + float(forward_looking_adjustment_pct or 0) / 100.0
        label_expr = pl.lit(bks[-1].get("label", "Last"))
        rate_expr = pl.lit(float(bks[-1]["loss_rate_pct"]))
        for b in reversed(bks[:-1]):
            cond = dpd.fill_null(0) <= float(b["max_days"])
            label_expr = pl.when(cond).then(pl.lit(b.get("label", f"<= {b['max_days']}"))).otherwise(label_expr)
            rate_expr = pl.when(cond).then(pl.lit(float(b["loss_rate_pct"]))).otherwise(rate_expr)
        out = df.with_columns(
            label_expr.alias("ifrs9_bucket"),
            (rate_expr * factor).clip(0.0, 100.0).alias("ifrs9_loss_rate_pct"),
        ).with_columns(
            (pl.col(amount_col).cast(pl.Float64) * pl.col("ifrs9_loss_rate_pct") / 100.0).alias("ifrs9_ecl_amount"))
        total = float(out["ifrs9_ecl_amount"].sum() or 0.0)
        if metrics_sink is not None:
            order = {str(b.get("label")): i for i, b in enumerate(buckets)}
            by = (out.group_by("ifrs9_bucket", maintain_order=True)
                  .agg(pl.col(amount_col).cast(pl.Float64).sum().alias("gross"),
                       pl.col("ifrs9_loss_rate_pct").first().alias("rate_pct"),
                       pl.col("ifrs9_ecl_amount").sum().alias("ecl"))
                  .rename({"ifrs9_bucket": "bucket"})
                  .with_columns(pl.col("bucket").replace_strict(order, default=len(order), return_dtype=pl.Int64).alias("_o"))
                  .sort("_o").drop("_o"))
            metrics_sink["provision_matrix"] = {"total_ecl": total, "buckets": by.to_dicts(),
                                                "forward_looking_adjustment_pct": forward_looking_adjustment_pct}
            if booked_allowance is not None:
                booked = float(booked_allowance)
                diff = total - booked
                pct = abs(diff) / total * 100.0 if total else (0.0 if booked == 0 else 100.0)
                metrics_sink["checks"] = [{
                    "name": "Booked allowance agrees with the provision matrix",
                    "passed": bool(pct <= float(tolerance_pct)),
                    "detail": f"matrix {total:,.2f}, booked {booked:,.2f}, difference {diff:,.2f} ({pct:.1f}%)"}]
        return out

    def calculate_scenario_weighted_ecl(
        self,
        df: pl.DataFrame,
        mapping: Dict[str, str],
        weights: Dict[str, float] = None,
        variance_threshold_pct: float = 20.0,
    ) -> pl.DataFrame:
        """
        Calculate a probability-weighted ECL across base/upside/downside
        macro scenarios, rather than a single point-estimate PD - and,
        where management's own booked ECL is available, flag a material
        variance against it.

        This is a deterministic, weighted-average alternative to a full
        Monte Carlo simulation: no random sampling, same reproducible
        result on every run, and it degrades gracefully to a plain
        EAD*PD*LGD calculation if only the base scenario's PD is mapped.

        Args:
            df: Input DataFrame
            mapping: Column mapping. Required: 'exposure' (EAD), 'lgd'.
                     At least one of 'pd_base' / 'pd_upside' / 'pd_downside'.
                     Optional: 'management_ecl' (management's booked ECL,
                     for the variance check).
            weights: Relative weight per scenario, e.g.
                     {'base': 0.5, 'upside': 0.25, 'downside': 0.25}.
                     Renormalized over whichever scenarios are actually
                     mapped, so an unmapped scenario doesn't silently zero
                     out part of the weight.
            variance_threshold_pct: Absolute % difference between the
                     recalculated and management's ECL above which
                     ifrs9_ecl_variance_flag is raised.

        Returns:
            DataFrame with 'ifrs9_weighted_pd', 'ifrs9_scenario_ecl', and
            (if management_ecl is mapped) 'ifrs9_ecl_variance',
            'ifrs9_ecl_variance_pct', 'ifrs9_ecl_variance_flag'.
        """
        ead_col = mapping.get('exposure')
        lgd_col = mapping.get('lgd')
        if not ead_col or not lgd_col or ead_col not in df.columns or lgd_col not in df.columns:
            raise ValueError("IFRS 9 scenario ECL: map the exposure (EAD) and LGD columns")

        weights = weights or {'base': 0.5, 'upside': 0.25, 'downside': 0.25}
        scenario_pd_cols = {
            scenario: mapping[f'pd_{scenario}']
            for scenario in weights
            if mapping.get(f'pd_{scenario}') and mapping[f'pd_{scenario}'] in df.columns
        }
        if not scenario_pd_cols:
            raise ValueError("IFRS 9 scenario ECL: map a PD column for at least one weighted scenario (pd_base, pd_upside, ...)")

        total_weight = sum(weights[s] for s in scenario_pd_cols)
        if total_weight <= 0:
            raise ValueError("IFRS 9 scenario ECL: scenario weights must add up to more than zero")

        weighted_pd_expr = None
        for scenario, col in scenario_pd_cols.items():
            term = pl.col(col) * (weights[scenario] / total_weight)
            weighted_pd_expr = term if weighted_pd_expr is None else weighted_pd_expr + term

        df = df.with_columns(weighted_pd_expr.alias("ifrs9_weighted_pd"))
        df = df.with_columns(
            (pl.col(ead_col) * pl.col("ifrs9_weighted_pd") * pl.col(lgd_col)).alias("ifrs9_scenario_ecl")
        )

        mgmt_col = mapping.get('management_ecl')
        if mgmt_col and mgmt_col in df.columns:
            df = df.with_columns(
                (pl.col("ifrs9_scenario_ecl") - pl.col(mgmt_col)).alias("ifrs9_ecl_variance")
            )
            df = df.with_columns(
                pl.when(pl.col("ifrs9_scenario_ecl") != 0)
                .then((pl.col("ifrs9_ecl_variance") / pl.col("ifrs9_scenario_ecl")).abs() * 100)
                .otherwise(pl.lit(0.0))
                .alias("ifrs9_ecl_variance_pct")
            )
            df = df.with_columns(
                (pl.col("ifrs9_ecl_variance_pct") > variance_threshold_pct).alias("ifrs9_ecl_variance_flag")
            )

        return df
