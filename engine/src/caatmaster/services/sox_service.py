"""
SOX Service for CAATmaster
Implements Sarbanes-Oxley (SOX) compliance tests: Segregation of Duties
(SoD) and IT General Controls (user access review).
"""
import polars as pl
from typing import Dict, List, Optional, Any, Tuple

class SoxService:
    """Service for SOX compliance analytics"""

    def analyze_sod_conflicts(
        self,
        df: pl.DataFrame,
        user_col: str,
        action_col: str,
        conflicts: List[Dict[str, Any]],
        object_col: Optional[str] = None,
        date_col: Optional[str] = None,
        window_days: Optional[float] = None,
        mitigations: Optional[List[Dict[str, Any]]] = None,
        metrics_sink: Optional[Dict[str, Any]] = None,
    ) -> pl.DataFrame:
        """Segregation of duties conflicts in an activity log (who did what)
        or a role-assignment table (who can do what).

        A conflict rule lists two or more roles/actions; a user breaches it
        by performing (or holding) all of them. Narrowing options:
          object_col   the roles must be performed on the same object -
                       the same vendor, invoice or journal - so "created
                       vendor V1 and paid vendor V1" counts, "created V1,
                       paid V2" doesn't
          date_col + window_days
                       all the roles must fall within that many days
        mitigations: [{"user", "conflict" (optional text matching the rule,
            blank = any), "reference" (the mitigating control)}]: a breach by
            that user is reported as mitigated, not as an open conflict.

        Columns added: sod_conflict_found (an open, unmitigated conflict on
        this row), sod_conflict_detail, sod_mitigated, sod_mitigation. Only
        the rows that make up a breach are flagged.
        """
        if not user_col or not action_col or user_col not in df.columns or action_col not in df.columns:
            raise ValueError(f"Segregation of duties: map the user and action columns (got {user_col!r}, {action_col!r})")
        for c, what in ((object_col, "object"), (date_col, "date")):
            if c and c not in df.columns:
                raise ValueError(f"Segregation of duties: {what} column {c!r} isn't in the data")
        if window_days is not None and not date_col:
            raise ValueError("Segregation of duties: a time window needs the date column")

        rules = []
        for rule in conflicts or []:
            roles = rule.get("roles") or [rule.get("role_a"), rule.get("role_b")]
            roles = [str(r) for r in roles if r not in (None, "")]
            if len(roles) >= 2:
                rules.append({"roles": roles, "severity": rule.get("severity", "High"),
                              "label": f"{rule.get('severity', 'High')}: {' + '.join(roles)}"})
        if not rules:
            raise ValueError("Segregation of duties: give at least one conflict rule with two or more roles")

        cols = [pl.col(user_col).cast(pl.Utf8).alias("_u"), pl.col(action_col).cast(pl.Utf8).alias("_a")]
        if object_col:
            cols.append(pl.col(object_col).cast(pl.Utf8).alias("_o"))
        if date_col and window_days is not None:
            d = df[date_col]
            if d.dtype == pl.Utf8:
                d = d.str.to_datetime(strict=False)
            elif d.dtype == pl.Date:
                d = d.cast(pl.Datetime)
            if d.dtype not in (pl.Datetime, pl.Datetime("us"), pl.Datetime("ns"), pl.Datetime("ms")) and not isinstance(d.dtype, pl.Datetime):
                raise ValueError(f"Segregation of duties: date column {date_col!r} doesn't hold dates")
            cols.append(pl.lit(d).alias("_t"))
        work = df.select(cols).with_row_index("_r")
        keys = ["_u"] + (["_o"] if object_col else [])
        window = float(window_days) if window_days is not None and date_col else None

        row_rules: Dict[int, List[str]] = {}
        breaches = []                       # (user, object, rule label)
        for rule in rules:
            roles = set(rule["roles"])
            sub = work.filter(pl.col("_a").is_in(list(roles)) & pl.col("_u").is_not_null())
            if object_col:
                sub = sub.filter(pl.col("_o").is_not_null())
            for key, g in sub.group_by(keys, maintain_order=True):
                if set(g["_a"].to_list()) < roles:
                    continue
                rows: List[int]
                if window is None:
                    rows = g["_r"].to_list()
                else:
                    g = g.drop_nulls("_t").sort("_t")
                    ts = [t.timestamp() / 86400.0 for t in g["_t"].to_list()]
                    acts, rids = g["_a"].to_list(), g["_r"].to_list()
                    hit, counts, left = set(), {}, 0
                    for right in range(len(ts)):
                        counts[acts[right]] = counts.get(acts[right], 0) + 1
                        while ts[right] - ts[left] > window:
                            counts[acts[left]] -= 1
                            if counts[acts[left]] == 0:
                                del counts[acts[left]]
                            left += 1
                        if roles <= set(counts):
                            hit.update(rids[left:right + 1])
                    rows = sorted(hit)
                if not rows:
                    continue
                key = key if isinstance(key, tuple) else (key,)
                breaches.append((key[0], key[1] if object_col else None, rule["label"]))
                for r in rows:
                    row_rules.setdefault(r, []).append(rule["label"])

        mit = [m for m in (mitigations or []) if str(m.get("user", "")).strip()]

        def mitigation_for(user: str, label: str) -> Optional[str]:
            for m in mit:
                if str(m["user"]).strip().lower() == str(user).strip().lower():
                    want = str(m.get("conflict") or "").strip().lower()
                    if not want or want in label.lower():
                        return str(m.get("reference") or "mitigated").strip()
            return None

        users = work["_u"].to_list()
        found, detail, mitigated, mitigation = [], [], [], []
        for r in range(work.height):
            labels = row_rules.get(r)
            if not labels:
                found.append(False); detail.append(None); mitigated.append(False); mitigation.append(None)
                continue
            refs = [mitigation_for(users[r], lb) for lb in labels]
            open_labels = [lb for lb, ref in zip(labels, refs) if ref is None]
            found.append(bool(open_labels))
            detail.append("; ".join(dict.fromkeys(labels)))
            mitigated.append(not open_labels)
            mitigation.append("; ".join(dict.fromkeys(r_ for r_ in refs if r_)) or None)

        if metrics_sink is not None:
            open_b = [b for b in breaches if mitigation_for(b[0], b[2]) is None]
            metrics_sink["sod"] = {
                "breaches": len(breaches), "open": len(open_b), "mitigated": len(breaches) - len(open_b),
                "users_with_open_conflicts": len({b[0] for b in open_b}),
                "basis": ("same " + object_col if object_col else "any object")
                         + (f", within {window:g} days" if window is not None else ""),
                "by_rule": {r["label"]: sum(1 for b in open_b if b[2] == r["label"]) for r in rules},
            }
        return df.with_columns(
            pl.Series("sod_conflict_found", found, dtype=pl.Boolean),
            pl.Series("sod_conflict_detail", detail, dtype=pl.Utf8),
            pl.Series("sod_mitigated", mitigated, dtype=pl.Boolean),
            pl.Series("sod_mitigation", mitigation, dtype=pl.Utf8),
        )

    def access_review_analysis(
        self,
        df: pl.DataFrame,
        status_col: str,
        terminated_values: Optional[List[str]] = None,
        activity_date_col: Optional[str] = None,
        termination_date_col: Optional[str] = None,
    ) -> pl.DataFrame:
        """
        Flag activity-log rows belonging to a terminated/inactive user -
        the classic SOX ITGC "user access review" test.

        Expects the activity log to already carry the user's status (and,
        optionally, their termination date) as columns - typically produced
        by joining an activity/transaction log to a user-master extract via
        the existing Join Datasets step before running this. This function
        only evaluates whatever status/dates are already present per row;
        it does not itself join two datasets.

        Args:
            df: Activity/transaction log, already joined to user status if
                a per-row flag from status alone isn't enough.
            status_col: Column holding the user's employment/account status.
            terminated_values: Status values that mean "should not have
                access" (case/whitespace-insensitive). Defaults to a common
                set: Terminated, Inactive, Disabled, Suspended.
            activity_date_col / termination_date_col: If both are present,
                also flags any activity recorded ON OR AFTER the user's
                termination date, regardless of what the status column says
                at the time this report is run (status may have since been
                corrected/cleared, but the activity still happened after
                termination).

        Returns:
            DataFrame with a new "access_review_flag" boolean column.
        """
        if status_col not in df.columns:
            raise ValueError(f"User access review: status column {status_col!r} isn't in the data")

        terminated_values = terminated_values or ["Terminated", "Inactive", "Disabled", "Suspended"]
        normalized = [v.strip().lower() for v in terminated_values]

        flag_expr = (
            pl.col(status_col).cast(pl.Utf8).str.strip_chars().str.to_lowercase().is_in(normalized)
        )

        has_dates = (
            activity_date_col and termination_date_col
            and activity_date_col in df.columns and termination_date_col in df.columns
        )
        if has_dates:
            flag_expr = flag_expr | (
                pl.col(activity_date_col).is_not_null()
                & pl.col(termination_date_col).is_not_null()
                & (pl.col(activity_date_col) >= pl.col(termination_date_col))
            )

        return df.with_columns(flag_expr.fill_null(False).alias("access_review_flag"))
