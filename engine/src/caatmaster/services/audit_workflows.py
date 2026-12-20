"""SOX control evaluation and ISA workflows - deterministic.

  control_evaluation    SOX 404 / ICFR: required sample per control frequency,
                        operating effectiveness, and each deficiency classed
                        as a deficiency, significant deficiency or material
                        weakness from its magnitude and likelihood, including
                        in aggregate per account or assertion.
  confirmation_tracking ISA 505: status of each confirmation, differences,
                        reconciling items, exceptions, coverage, chasers.
  related_party_match   ISA 550: transactions with parties on the related
                        party list, by normalised name or identifier.
  subsequent_events     ISA 560: post year-end transactions above a
                        threshold or matching keywords, with an indicator of
                        whether they may relate to conditions at year end.
  group_scoping         ISA 600: each component's share of group measures,
                        significance, coverage of the scoped-in components
                        and component materiality.

The auditor sets every threshold; the rules are written out in the
results, so a reviewer can see why each line came out as it did.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional

import polars as pl

YES = {"y", "yes", "true", "1", "effective", "pass", "passed", "ok"}
NO = {"n", "no", "false", "0", "ineffective", "not effective", "fail", "failed", "deficient"}


def _yes_no(v: Any) -> Optional[bool]:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    if t in YES:
        return True
    if t in NO:
        return False
    return None


def _num(v: Any) -> Optional[float]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def _need(df: pl.DataFrame, mapping: Dict[str, str], keys: List[str], what: str) -> None:
    missing = [k.replace("_", " ") for k in keys if not mapping.get(k)]
    if missing:
        raise ValueError(f"{what}: map {', '.join(missing)}")
    bad = [f"{k} -> {c}" for k, c in mapping.items() if c and c not in df.columns]
    if bad:
        raise ValueError(f"{what}: mapped columns aren't in the data: " + "; ".join(bad))


def _col(df: pl.DataFrame, mapping: Dict[str, str], key: str) -> List[Any]:
    c = mapping.get(key)
    return df[c].to_list() if c else [None] * df.height


# --------------------------------------------------------------------- SOX
# Minimum sample sizes by control frequency (manual controls, low risk of
# failure). Common practice in ICFR testing; the auditor can raise them.
SAMPLE_SIZES = {"annual": 1, "quarterly": 2, "monthly": 2, "weekly": 5, "daily": 20, "multiple daily": 25,
                "recurring": 25}
_FREQ_ALIASES = {"annually": "annual", "yearly": "annual", "year-end": "annual", "quarter": "quarterly",
                 "month": "monthly", "month-end": "monthly", "week": "weekly", "day": "daily",
                 "multiple times a day": "multiple daily", "multiple times per day": "multiple daily",
                 "many times a day": "multiple daily", "transactional": "recurring", "per transaction": "recurring",
                 "ad hoc": "recurring", "as needed": "recurring"}
LEVELS = ["None", "Deficiency", "Significant deficiency", "Material weakness"]


def _frequency(v: Any) -> Optional[str]:
    t = re.sub(r"\s+", " ", str(v or "").strip().lower())
    t = _FREQ_ALIASES.get(t, t)
    return t if t in SAMPLE_SIZES else None


def control_evaluation(df: pl.DataFrame, mapping: Dict[str, str], materiality: float, significant_threshold: float,
                       sample_sizes: Optional[Dict[str, float]] = None,
                       metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Evaluate tested controls (one row per control) and classify deficiencies.

    mapping: control_id, frequency, tested (items tested), deviations;
      optional design_effective, automated, key_control, potential_misstatement,
      likelihood (remote / reasonably possible / probable),
      compensating_control (effective compensating control: yes/no),
      group (account or assertion, for aggregation).
    materiality / significant_threshold: amounts; typically
      {{materiality}} and {{performance_materiality}}.

    Rules (written to sox_rationale for each control):
      required sample   by frequency (overridable); 1 for an automated control
      not effective     design not effective, or any deviation in the sample
      not concluded     fewer items tested than required
      level             remote likelihood -> deficiency; else potential
                        misstatement >= materiality -> material weakness;
                        >= significant threshold -> significant deficiency;
                        else deficiency; an effective compensating control
                        lowers the level by one
      in aggregate      deficiencies that are not remote, summed per group;
                        the same thresholds give the group's level
    """
    _need(df, mapping, ["control_id", "frequency", "tested", "deviations"], "Control evaluation")
    if materiality is None or significant_threshold is None:
        raise ValueError("Control evaluation: set materiality and the significant deficiency threshold")
    mat, sig = float(materiality), float(significant_threshold)
    if not 0 < sig <= mat:
        raise ValueError("Control evaluation: the significant deficiency threshold must be above 0 and at most materiality")
    sizes = dict(SAMPLE_SIZES)
    for k, v in (sample_sizes or {}).items():
        if v not in (None, ""):
            sizes[k] = int(float(v))

    ids = [str(x) if x is not None else None for x in _col(df, mapping, "control_id")]
    freq = _col(df, mapping, "frequency")
    tested = [_num(x) for x in _col(df, mapping, "tested")]
    devs = [_num(x) for x in _col(df, mapping, "deviations")]
    design = [_yes_no(x) for x in _col(df, mapping, "design_effective")]
    auto = [_yes_no(x) for x in _col(df, mapping, "automated")]
    mag = [_num(x) for x in _col(df, mapping, "potential_misstatement")]
    like = [str(x or "").strip().lower() for x in _col(df, mapping, "likelihood")]
    comp = [_yes_no(x) for x in _col(df, mapping, "compensating_control")]
    group = [str(x) if x not in (None, "") else None for x in _col(df, mapping, "group")]

    req, conclusion, level, why, flag = [], [], [], [], []
    for i in range(df.height):
        f = _frequency(freq[i])
        notes: List[str] = []
        r = 1 if auto[i] else (sizes[f] if f else None)
        req.append(r)
        if r is None:
            conclusion.append("Not concluded"); level.append(None); flag.append(True)
            why.append(f"frequency '{freq[i]}' not recognised: use annual, quarterly, monthly, weekly, daily, "
                       "multiple daily or recurring"); continue
        n_t, n_d = tested[i], devs[i]
        if n_t is None or n_d is None:
            conclusion.append("Not concluded"); level.append(None); flag.append(True)
            why.append("items tested and deviations must be numbers"); continue
        design_bad = design[i] is False
        if not design_bad and n_d == 0 and n_t < r:
            conclusion.append("Not concluded"); level.append(None); flag.append(True)
            why.append(f"{n_t:g} tested, {r} required for a {('automated' if auto[i] else f)} control"); continue
        if not design_bad and n_d == 0:
            conclusion.append("Effective"); level.append("None"); flag.append(False)
            why.append(f"{n_t:g} tested (required {r}), no deviations"); continue
        conclusion.append("Not effective")
        notes.append("design not effective" if design_bad else f"{n_d:g} deviation(s) in {n_t:g}")
        if like[i] == "remote":
            lv = 1; notes.append("likelihood remote")
        elif mag[i] is None:
            lv = 1; notes.append("potential misstatement not assessed: assess it to classify beyond a deficiency")
        else:
            lv = 3 if mag[i] >= mat else 2 if mag[i] >= sig else 1
            notes.append(f"potential misstatement {mag[i]:,.2f} vs materiality {mat:,.2f} / threshold {sig:,.2f}"
                         + (f", likelihood {like[i]}" if like[i] else ", likelihood not stated: treated as reasonably possible"))
        if comp[i] and lv > 1:
            lv -= 1; notes.append("effective compensating control: one level lower")
        level.append(LEVELS[lv]); flag.append(lv >= 2 or "not assessed" in "; ".join(notes))
        why.append("; ".join(notes))

    # Aggregation per group of the deficiencies that aren't remote.
    agg_sum: Dict[str, float] = {}
    for i in range(df.height):
        if group[i] and conclusion[i] == "Not effective" and like[i] != "remote" and mag[i]:
            agg_sum[group[i]] = agg_sum.get(group[i], 0.0) + mag[i]
    agg_level = {g: LEVELS[3 if v >= mat else 2 if v >= sig else 1] for g, v in agg_sum.items()}

    out = df.with_columns(
        pl.Series("sox_required_sample", req, dtype=pl.Int64),
        pl.Series("sox_conclusion", conclusion, dtype=pl.Utf8),
        pl.Series("sox_deficiency_level", level, dtype=pl.Utf8),
        pl.Series("sox_aggregate_level", [agg_level.get(g) if g else None for g in group], dtype=pl.Utf8),
        pl.Series("sox_rationale", why, dtype=pl.Utf8),
        pl.Series("sox_attention_flag", flag, dtype=pl.Boolean),
    )
    if metrics_sink is not None:
        counts = {lv: level.count(lv) for lv in LEVELS[1:]}
        not_concluded = conclusion.count("Not concluded")
        agg_mw = [g for g, lv in agg_level.items() if lv == "Material weakness"]
        agg_sd = [g for g, lv in agg_level.items() if lv == "Significant deficiency"]
        metrics_sink["sox"] = {"controls": df.height, "effective": conclusion.count("Effective"),
                               "not_effective": conclusion.count("Not effective"), "not_concluded": not_concluded,
                               **{k.lower().replace(" ", "_"): v for k, v in counts.items()},
                               "aggregate": {g: {"potential_misstatement": round(v, 2), "level": agg_level[g]}
                                             for g, v in agg_sum.items()}}
        metrics_sink["checks"] = [
            {"name": "Every control tested to the required sample", "passed": not_concluded == 0,
             "detail": f"{not_concluded} control(s) not concluded"},
            {"name": "No material weakness", "passed": counts["Material weakness"] == 0 and not agg_mw,
             "detail": f"{counts['Material weakness']} individually"
                       + (f"; in aggregate: {', '.join(agg_mw)}" if agg_mw else "")},
            {"name": "No significant deficiency", "passed": counts["Significant deficiency"] == 0 and not agg_sd,
             "detail": f"{counts['Significant deficiency']} individually"
                       + (f"; in aggregate: {', '.join(agg_sd)}" if agg_sd else "")},
        ]
    return out


# ----------------------------------------------------------------- ISA 505
def _date(v: Any) -> Optional[dt.date]:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    t = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    return None


def confirmation_tracking(df: pl.DataFrame, mapping: Dict[str, str], as_of_date: Optional[str] = None,
                          chase_after_days: float = 14, tolerance: float = 0.5,
                          population_total: Optional[float] = None, letter_template: Optional[str] = None,
                          metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Track and reconcile external confirmations (one row per request).

    mapping: party, book_balance; optional confirmed_amount, sent_date,
      response_date, reconciling_items (explained differences, e.g. cash in
      transit), alternative_procedures_amount (balance verified by other
      evidence where no reply came).
    Status: Not sent / Awaiting reply / No reply: chase or alternative
      procedures / Alternative procedures done / Agreed / Agreed after
      reconciling items / Exception.
    letter_template: optional text with {party}, {balance} and {date};
      fills conf_request so requests can be mail-merged.
    """
    _need(df, mapping, ["party", "book_balance"], "Confirmations")
    asof = _date(as_of_date) if as_of_date else dt.date.today()
    if as_of_date and asof is None:
        raise ValueError(f"Confirmations: as-of date {as_of_date!r} isn't a date (use YYYY-MM-DD)")
    party = _col(df, mapping, "party")
    book = [_num(x) for x in _col(df, mapping, "book_balance")]
    conf = [_num(x) for x in _col(df, mapping, "confirmed_amount")]
    sent = [_date(x) for x in _col(df, mapping, "sent_date")]
    resp = [_date(x) for x in _col(df, mapping, "response_date")]
    recon = [_num(x) or 0.0 for x in _col(df, mapping, "reconciling_items")]
    alt = [_num(x) for x in _col(df, mapping, "alternative_procedures_amount")]
    has_sent = bool(mapping.get("sent_date"))

    status, diff, unexpl, days, flag = [], [], [], [], []
    for i in range(df.height):
        b = book[i] or 0.0
        replied = conf[i] is not None or resp[i] is not None
        d = (asof - sent[i]).days if sent[i] else None
        days.append(d if not replied else ((resp[i] - sent[i]).days if resp[i] and sent[i] else None))
        if replied and conf[i] is not None:
            dif = round(b - conf[i], 2)
            u = round(dif - recon[i], 2)
            diff.append(dif); unexpl.append(u)
            if abs(dif) <= tolerance:
                status.append("Agreed"); flag.append(False)
            elif abs(u) <= tolerance:
                status.append("Agreed after reconciling items"); flag.append(False)
            else:
                status.append("Exception"); flag.append(True)
            continue
        diff.append(None); unexpl.append(None)
        if replied:
            status.append("Exception"); flag.append(True)          # replied without an amount
        elif alt[i] is not None:
            ok = abs(b - alt[i]) <= tolerance
            status.append("Alternative procedures done" if ok else "Exception"); flag.append(not ok)
        elif has_sent and sent[i] is None:
            status.append("Not sent"); flag.append(True)
        elif d is not None and d < chase_after_days:
            status.append("Awaiting reply"); flag.append(False)
        else:
            status.append("No reply: chase or alternative procedures"); flag.append(True)

    out = df.with_columns(
        pl.Series("conf_status", status, dtype=pl.Utf8),
        pl.Series("conf_difference", diff, dtype=pl.Float64),
        pl.Series("conf_unexplained_difference", unexpl, dtype=pl.Float64),
        pl.Series("conf_days", days, dtype=pl.Int64),
        pl.Series("conf_attention_flag", flag, dtype=pl.Boolean),
    )
    if letter_template:
        def fill(i):
            try:
                return letter_template.format(party=party[i], balance=f"{(book[i] or 0):,.2f}", date=asof.isoformat())
            except (KeyError, IndexError, ValueError) as e:
                raise ValueError(f"Confirmations: the letter template can use {{party}}, {{balance}} and {{date}} only ({e})")
        out = out.with_columns(pl.Series("conf_request", [fill(i) for i in range(df.height)], dtype=pl.Utf8))
    if metrics_sink is not None:
        total_book = sum(abs(b or 0) for b in book)
        covered = sum(abs(book[i] or 0) for i in range(df.height)
                      if status[i] in ("Agreed", "Agreed after reconciling items", "Alternative procedures done"))
        exceptions = [i for i, s in enumerate(status) if s == "Exception"]
        open_ = [i for i, s in enumerate(status) if s in ("Not sent", "Awaiting reply", "No reply: chase or alternative procedures")]
        m = {"requests": df.height, "by_status": {s: status.count(s) for s in dict.fromkeys(status)},
             "sample_book_total": round(total_book, 2), "verified_total": round(covered, 2),
             "unexplained_differences": round(sum(abs(unexpl[i] or 0) for i in exceptions), 2)}
        if population_total:
            m["coverage_of_population_pct"] = round(100 * covered / abs(float(population_total)), 2)
        metrics_sink["confirmations"] = m
        metrics_sink["checks"] = [
            {"name": "Every confirmation resolved (reply or alternative procedures)", "passed": not open_,
             "detail": f"{len(open_)} still open"},
            {"name": "No confirmation exceptions", "passed": not exceptions,
             "detail": f"{len(exceptions)} exception(s), unexplained {m['unexplained_differences']:,.2f}"},
        ]
    return out


# ----------------------------------------------------------------- ISA 550
_SUFFIXES = r"\b(limited|ltd|plc|inc|incorporated|llc|llp|lp|corp|corporation|co|company|gmbh|sa|ag|bv|nv|pty|nig|nigeria)\b"


def normalise_name(v: Any) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", str(v or "").lower().replace("&", " and "))
    t = re.sub(_SUFFIXES, " ", t)
    return re.sub(r"\s+", " ", t).strip()


def related_party_match(df: pl.DataFrame, name_column: str, parties: List[Dict[str, Any]],
                        identifier_column: Optional[str] = None, amount_column: Optional[str] = None,
                        metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Match transactions to the related party list (ISA 550).

    parties: [{"name", "identifier" (tax ID, bank account, vendor code;
      optional), "relationship"}]. A row matches on the identifier (exact),
      or on the name after normalising case, punctuation and legal suffixes
      (Ltd, Plc, Limited, Inc ...). Both rules are exact, so a match is never
      a guess; near-misses are left to the fuzzy match tools.
    Adds rp_match, rp_party, rp_relationship, rp_match_basis.
    """
    if not name_column or name_column not in df.columns:
        raise ValueError(f"Related parties: the counterparty name column {name_column!r} isn't in the data")
    if identifier_column and identifier_column not in df.columns:
        raise ValueError(f"Related parties: identifier column {identifier_column!r} isn't in the data")
    plist = [p for p in (parties or []) if str(p.get("name") or "").strip() or str(p.get("identifier") or "").strip()]
    if not plist:
        raise ValueError("Related parties: list at least one related party")
    by_name = {normalise_name(p.get("name")): p for p in plist if normalise_name(p.get("name"))}
    by_id = {re.sub(r"\s+", "", str(p.get("identifier"))).upper(): p for p in plist if str(p.get("identifier") or "").strip()}
    names = df[name_column].to_list()
    ids = df[identifier_column].to_list() if identifier_column else [None] * df.height
    match, who, rel, basis = [], [], [], []
    for n, i in zip(names, ids):
        p, b = None, None
        key = re.sub(r"\s+", "", str(i)).upper() if i not in (None, "") else None
        if key and key in by_id:
            p, b = by_id[key], "identifier"
        elif normalise_name(n) in by_name:
            p, b = by_name[normalise_name(n)], "name"
        match.append(p is not None); who.append(str(p.get("name") or p.get("identifier")) if p else None)
        rel.append(str(p.get("relationship") or "") or None if p else None); basis.append(b)
    out = df.with_columns(pl.Series("rp_match", match, dtype=pl.Boolean), pl.Series("rp_party", who, dtype=pl.Utf8),
                          pl.Series("rp_relationship", rel, dtype=pl.Utf8), pl.Series("rp_match_basis", basis, dtype=pl.Utf8))
    if metrics_sink is not None:
        hits = out.filter(pl.col("rp_match"))
        by_party = {}
        for r in hits.iter_rows(named=True):
            e = by_party.setdefault(r["rp_party"], {"transactions": 0, "amount": 0.0})
            e["transactions"] += 1
            if amount_column and amount_column in out.columns:
                e["amount"] += float(_num(r[amount_column]) or 0)
        not_seen = [str(p.get("name") or p.get("identifier")) for p in plist
                    if str(p.get("name") or p.get("identifier")) not in by_party]
        metrics_sink["related_parties"] = {"listed": len(plist), "transactions": hits.height, "by_party": by_party,
                                           "listed_with_no_transactions": not_seen}
        metrics_sink["checks"] = [{"name": "Related party transactions identified for disclosure (IAS 24)",
                                   "passed": True, "detail": f"{hits.height} transaction(s) with {len(by_party)} related part(ies)"}]
    return out


# ----------------------------------------------------------------- ISA 560
DEFAULT_KEYWORDS = ["credit note", "write off", "write-off", "settlement", "legal", "lawsuit", "litigation", "impairment",
                    "claim", "penalty", "refund", "restructur", "fire", "flood", "loss"]


def subsequent_events(df: pl.DataFrame, date_column: str, year_end: str, review_to: str,
                      amount_column: Optional[str] = None, threshold: Optional[float] = None,
                      description_column: Optional[str] = None, keywords: Optional[List[str]] = None,
                      related_date_column: Optional[str] = None,
                      metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Review transactions after the year end (ISA 560).

    Flags rows dated after year_end and up to review_to (the date of the
    auditor's report, or the review date) whose amount is at or above the
    threshold, or whose description contains a keyword. With a related
    date (e.g. the original invoice date of a credit note) on or before the
    year end, the row is marked 'may be adjusting' (it may reflect a
    condition that existed at year end); otherwise 'review: adjusting or
    non-adjusting'. The classification itself is the auditor's (IAS 10).
    """
    ye, rt = _date(year_end), _date(review_to)
    if not ye or not rt:
        raise ValueError("Subsequent events: give the year end and review-to dates (YYYY-MM-DD)")
    if rt <= ye:
        raise ValueError("Subsequent events: the review-to date must be after the year end")
    for c, what in ((date_column, "date"), (amount_column, "amount"), (description_column, "description"),
                    (related_date_column, "related date")):
        if c and c not in df.columns:
            raise ValueError(f"Subsequent events: {what} column {c!r} isn't in the data")
    if not date_column:
        raise ValueError("Subsequent events: choose the transaction date column")
    if threshold in (None, "") and not description_column:
        raise ValueError("Subsequent events: set an amount threshold, a description column for keywords, or both")
    kws = [k.strip().lower() for k in (keywords if keywords is not None else DEFAULT_KEYWORDS) if str(k).strip()]
    dates = [_date(x) for x in df[date_column].to_list()]
    amts = [_num(x) for x in df[amount_column].to_list()] if amount_column else [None] * df.height
    descs = [str(x or "").lower() for x in df[description_column].to_list()] if description_column else [""] * df.height
    rel = [_date(x) for x in df[related_date_column].to_list()] if related_date_column else [None] * df.height
    thr = float(threshold) if threshold not in (None, "") else None
    in_win, flag, reason, kind = [], [], [], []
    for d, a, s, r in zip(dates, amts, descs, rel):
        w = bool(d and ye < d <= rt)
        in_win.append(w)
        why = []
        if w and thr is not None and a is not None and abs(a) >= thr:
            why.append(f"amount {a:,.2f} at or above {thr:,.2f}")
        if w and kws:
            hit = [k for k in kws if k in s]
            if hit:
                why.append("mentions " + ", ".join(hit[:3]))
        flag.append(bool(why)); reason.append("; ".join(why) or None)
        kind.append(None if not why else ("may be adjusting: relates to " + r.isoformat() if r and r <= ye
                                          else "review: adjusting or non-adjusting"))
    out = df.with_columns(pl.Series("se_in_review_period", in_win, dtype=pl.Boolean),
                          pl.Series("se_flag", flag, dtype=pl.Boolean), pl.Series("se_reason", reason, dtype=pl.Utf8),
                          pl.Series("se_indicator", kind, dtype=pl.Utf8))
    if metrics_sink is not None:
        n_adj = sum(1 for k in kind if k and k.startswith("may be adjusting"))
        unparsed = sum(1 for d in dates if d is None)
        metrics_sink["subsequent_events"] = {"year_end": ye.isoformat(), "review_to": rt.isoformat(),
                                             "in_period": sum(in_win), "flagged": sum(flag), "may_be_adjusting": n_adj,
                                             "dates_not_read": unparsed}
        metrics_sink["checks"] = [
            {"name": "Every transaction date could be read", "passed": unparsed == 0, "detail": f"{unparsed} unreadable date(s)"},
            {"name": "Subsequent events flagged for review", "passed": sum(flag) == 0,
             "detail": f"{sum(flag)} flagged, {n_adj} may be adjusting"},
        ]
    return out


# ----------------------------------------------------------------- ISA 600
def group_scoping(df: pl.DataFrame, component_column: str, measure_columns: List[str], group_materiality: float,
                  significance_pct: float = 15.0, coverage_target_pct: float = 70.0,
                  component_materiality_pct: float = 60.0, scoped_in_column: Optional[str] = None,
                  metrics_sink: Optional[Dict[str, Any]] = None) -> pl.DataFrame:
    """Scope a group audit (ISA 600).

    For each component: its share of each group measure (revenue, total
    assets, profit before tax ...). A component is 'significant (size)' when
    any share reaches significance_pct. Coverage: the components scoped in
    (significant ones, plus any marked in scoped_in_column) must reach
    coverage_target_pct of every measure; if not, the largest remaining
    components are proposed in order until it does. Component materiality
    is component_materiality_pct of group materiality, never above it.
    """
    if component_column not in df.columns:
        raise ValueError(f"Group scoping: component column {component_column!r} isn't in the data")
    ms = [m for m in (measure_columns or []) if m]
    if not ms:
        raise ValueError("Group scoping: choose at least one measure, e.g. revenue or total assets")
    for m in ms + ([scoped_in_column] if scoped_in_column else []):
        if m not in df.columns:
            raise ValueError(f"Group scoping: column {m!r} isn't in the data")
    if not group_materiality or float(group_materiality) <= 0:
        raise ValueError("Group scoping: set group materiality (e.g. {{materiality}})")
    if not 0 < float(component_materiality_pct) <= 100:
        raise ValueError("Group scoping: component materiality must be above 0% and at most 100% of group materiality")
    text = [m for m in ms if all(_num(x) is None for x in df[m].to_list())]
    if text:
        raise ValueError("Group scoping: these measures aren't numbers: " + ", ".join(text))
    vals = {m: [abs(_num(x) or 0.0) for x in df[m].to_list()] for m in ms}
    totals = {m: sum(v) for m, v in vals.items()}
    if any(t == 0 for t in totals.values()):
        raise ValueError("Group scoping: a measure totals zero: " + ", ".join(m for m, t in totals.items() if t == 0))
    share = {m: [100 * x / totals[m] for x in vals[m]] for m in ms}
    n = df.height
    sig = [any(share[m][i] >= significance_pct for m in ms) for i in range(n)]
    chosen = [bool(_yes_no(x)) for x in df[scoped_in_column].to_list()] if scoped_in_column else [False] * n
    scoped = [s or c for s, c in zip(sig, chosen)]

    def coverage(sel):
        return {m: sum(share[m][i] for i in range(n) if sel[i]) for m in ms}

    proposed = [False] * n
    cov = coverage(scoped)
    while any(cov[m] < coverage_target_pct for m in ms):
        rest = [i for i in range(n) if not scoped[i] and not proposed[i]]
        if not rest:
            break
        short = [m for m in ms if cov[m] < coverage_target_pct]
        best = max(rest, key=lambda i: (sum(share[m][i] for m in short), -i))
        proposed[best] = True
        cov = coverage([scoped[i] or proposed[i] for i in range(n)])
    cm = round(float(group_materiality) * float(component_materiality_pct) / 100.0, 2)
    scope = ["Significant (size)" if sig[i] else "Scoped in (auditor)" if chosen[i]
             else "Proposed for coverage" if proposed[i] else "Analytical review only" for i in range(n)]
    out = df.with_columns(
        *[pl.Series(f"share_{m}_pct", [round(x, 2) for x in share[m]], dtype=pl.Float64) for m in ms],
        pl.Series("component_scope", scope, dtype=pl.Utf8),
        pl.Series("component_materiality", [cm if s != "Analytical review only" else None for s in scope], dtype=pl.Float64),
    )
    if metrics_sink is not None:
        final = coverage([s != "Analytical review only" for s in scope])
        metrics_sink["group_scoping"] = {"components": n, "significant": sum(sig), "proposed": sum(proposed),
                                         "coverage_pct": {m: round(v, 2) for m, v in final.items()},
                                         "component_materiality": cm}
        metrics_sink["checks"] = [{"name": f"Scoped-in components cover {coverage_target_pct:g}% of each measure",
                                   "passed": all(v >= coverage_target_pct for v in final.values()),
                                   "detail": ", ".join(f"{m} {v:.1f}%" for m, v in final.items())}]
    return out
