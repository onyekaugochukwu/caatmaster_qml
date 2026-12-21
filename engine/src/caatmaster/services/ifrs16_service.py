"""
IFRS 16 Service for CAATmaster
Implements lease liability / ROU asset calculation from a lease schedule,
and an incremental borrowing rate (IBR) reasonableness check against a
user-supplied benchmark rate.
"""
import polars as pl
from typing import Dict, Optional, Any


def _pv_ordinary_annuity(payment: pl.Expr, rate: pl.Expr, periods: pl.Expr, in_advance: bool = False) -> pl.Expr:
    """Present value of the remaining payments. Payments at period end
    (in arrears): PV = payment * (1 - (1+rate)^-periods) / rate. Payments at
    period start (in advance, common for property leases): the same times
    (1 + rate). The rate=0 case is a straight sum of payments."""
    pv = (
        pl.when(rate == 0)
        .then(payment * periods)
        .otherwise(payment * (1 - (1 + rate) ** (-periods)) / rate)
    )
    return pl.when(rate == 0).then(pv).otherwise(pv * (1 + rate)) if in_advance else pv


class IFRS16Service:
    """Service for IFRS 16 lease liability and IBR analytics"""

    def calculate_lease_liability(
        self,
        df: pl.DataFrame,
        mapping: Dict[str, str],
        threshold_bps: float = 50.0,
        payment_timing: str = "arrears",
        tolerance_pct: float = 1.0,
        metrics_sink: Optional[Dict[str, Any]] = None,
    ) -> pl.DataFrame:
        """
        Calculate the lease liability (and ROU asset) as the present value
        of remaining lease payments, one row per lease. Optionally,
        recalculates the same liability using a benchmark rate (e.g.
        risk-free rate + credit spread, supplied by the user - this does
        NOT build or assume a credit-spread model itself) and flags leases
        whose management-selected IBR deviates from it by more than a
        threshold, quantifying the resulting liability difference.

        Args:
            df: Input DataFrame, one row per lease.
            mapping: Column mapping.
                Required: 'payment' (periodic payment amount),
                          'periods' (number of remaining payment periods),
                          'management_ibr' (decimal rate per period, e.g.
                          0.005 for a 6%/yr rate on monthly payments).
                Optional: 'booked_liability' (the liability in the books,
                          compared with the recalculation),
                          'benchmark_ibr' (a rate, in the same periodicity,
                          to compare management's IBR against - triggers
                          the reasonableness check when present),
                          'initial_direct_costs', 'lease_incentives'
                          (both roll into the ROU asset, not the liability).
            payment_timing: "arrears" (end of each period, the default) or
                "advance" (start of each period).
            tolerance_pct: with 'booked_liability' mapped, the % difference
                between the recalculated and booked liability above which
                ifrs16_booked_flag is raised.
            threshold_bps: Basis points of IBR deviation above which
                ifrs16_ibr_flag is raised. A deviation this size is a
                starting point for follow-up, not proof of misstatement -
                IBR estimation legitimately varies by lease term/security.

        Returns:
            DataFrame with 'ifrs16_lease_liability', 'ifrs16_rou_asset',
            and - if benchmark_ibr is mapped - 'ifrs16_benchmark_liability',
            'ifrs16_ibr_deviation_bps', 'ifrs16_liability_understatement'
            (benchmark liability minus management's; positive means
            management's higher IBR produced a lower recorded liability
            than the benchmark rate would have), and 'ifrs16_ibr_flag'.
        """
        payment_col = mapping.get('payment')
        periods_col = mapping.get('periods')
        ibr_col = mapping.get('management_ibr')
        required = [payment_col, periods_col, ibr_col]
        if not all(required) or not all(c in df.columns for c in required):
            raise ValueError("IFRS 16: map the payment, number of periods and IBR columns (all three are required)")

        if payment_timing not in ("arrears", "advance"):
            raise ValueError(f"IFRS 16: payment timing must be 'arrears' or 'advance', got {payment_timing!r}")
        advance = payment_timing == "advance"
        df = df.with_columns(
            _pv_ordinary_annuity(pl.col(payment_col), pl.col(ibr_col), pl.col(periods_col), advance)
            .round(2).alias("ifrs16_lease_liability")
        )
        booked_col = mapping.get('booked_liability')
        if booked_col:
            if booked_col not in df.columns:
                raise ValueError(f"IFRS 16: booked liability column {booked_col!r} isn't in the data")
            df = df.with_columns(
                (pl.col(booked_col).cast(pl.Float64, strict=False) - pl.col("ifrs16_lease_liability")).round(2)
                .alias("ifrs16_booked_difference"))
            df = df.with_columns(
                (pl.col("ifrs16_booked_difference").abs()
                 > pl.col("ifrs16_lease_liability").abs() * (float(tolerance_pct) / 100.0)).fill_null(True)
                .alias("ifrs16_booked_flag"))

        rou_expr = pl.col("ifrs16_lease_liability")
        idc_col = mapping.get('initial_direct_costs')
        incentive_col = mapping.get('lease_incentives')
        if idc_col and idc_col in df.columns:
            rou_expr = rou_expr + pl.col(idc_col)
        if incentive_col and incentive_col in df.columns:
            rou_expr = rou_expr - pl.col(incentive_col)
        df = df.with_columns(rou_expr.alias("ifrs16_rou_asset"))

        benchmark_col = mapping.get('benchmark_ibr')
        if benchmark_col and benchmark_col in df.columns:
            df = df.with_columns(
                _pv_ordinary_annuity(pl.col(payment_col), pl.col(benchmark_col), pl.col(periods_col), advance)
                .round(2).alias("ifrs16_benchmark_liability")
            )
            df = df.with_columns([
                ((pl.col(ibr_col) - pl.col(benchmark_col)) * 10000).round(2).alias("ifrs16_ibr_deviation_bps"),
                (pl.col("ifrs16_benchmark_liability") - pl.col("ifrs16_lease_liability"))
                .alias("ifrs16_liability_understatement"),
            ])
            df = df.with_columns(
                (pl.col("ifrs16_ibr_deviation_bps").abs() > threshold_bps).alias("ifrs16_ibr_flag")
            )

        if metrics_sink is not None:
            m = {"payment_timing": payment_timing,
                 "recalculated_liability": round(float(df["ifrs16_lease_liability"].sum() or 0), 2)}
            if booked_col:
                booked = round(float(df[booked_col].cast(pl.Float64, strict=False).sum() or 0), 2)
                n_flag = int(df["ifrs16_booked_flag"].sum())
                m.update(booked_liability=booked, difference=round(booked - m["recalculated_liability"], 2),
                         leases_outside_tolerance=n_flag)
                metrics_sink.setdefault("checks", []).append({
                    "name": f"Booked lease liabilities agree to recalculation within {float(tolerance_pct):g}%",
                    "passed": bool(n_flag == 0),
                    "detail": f"{n_flag} of {df.height} leases differ; booked {booked:,.2f} vs recalculated "
                              f"{m['recalculated_liability']:,.2f} (payments in {payment_timing})"})
            metrics_sink["ifrs16"] = m
        return df
