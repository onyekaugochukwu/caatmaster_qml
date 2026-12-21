"""Safe import: every record in a file is accounted for.

    records in file = rows loaded + rows rejected

or the import fails. A record that can't be read (a ragged row, a stray or
unclosed quote, a value that doesn't fit the column's type when a data
contract demands it) is never dropped or blanked: it goes to a rejects
table with its line number, its raw text and the reason, and the auditor
sees it.

How delimited text is read:

1.  The bytes are decoded strictly. UTF-8 (with or without a BOM) and
    UTF-16/32 with a BOM are recognised; anything else is read as
    Windows-1252 and said so. Undecodable bytes are an error naming the
    line, never replacement characters.
2.  The delimiter, line ending and header row are detected (or taken from
    the contract) and recorded with the dataset.
3.  An independent scan, separate from the parser, splits the text into
    records itself. Each line is checked against the shape of a
    well-formed record; a line that isn't one on its own is joined with
    the following lines only while that produces a well-formed record (a
    quoted value with line breaks in it). If no join works, that line alone
    is rejected and the scan carries on at the next line, so one unclosed
    quote cannot swallow the rest of the file.
4.  Records with the wrong number of values are rejected.
5.  Only the good records are handed to Polars, all as text, and Polars
    must return exactly that many rows.
6.  Column types are inferred without ever losing a value: a column becomes
    a number, date or true/false only if every non-empty value converts;
    otherwise it stays text and the report says why. Values with leading
    zeros and very long digit strings stay text (IDs, bank accounts).
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import polars as pl

DELIMITERS = [",", "\t", ";", "|"]
DELIMITER_NAMES = {",": "comma", "\t": "tab", ";": "semicolon", "|": "pipe"}
MAX_JOIN_LINES = 200          # longest quoted value with line breaks we will join
MAX_INT_DIGITS = 15           # longer digit strings are kept as text (IDs)
REJECT_SCHEMA = {"line": pl.Int64, "raw": pl.Utf8, "reason": pl.Utf8}


class SafeImportError(Exception):
    """The file could not be read safely. `result`, when present, holds what
    was read (including the rejects) so a caller can show it."""

    def __init__(self, message: str, result: Optional["ImportResult"] = None):
        super().__init__(message)
        self.result = result


class ImportIntegrityError(SafeImportError):
    """The independent count and the parser disagree: never load the data."""


# ----------------------------------------------------------------- reports

@dataclass
class ImportReport:
    file_name: str = ""
    file_kind: str = ""                     # csv | text | excel | parquet | json | fixed_width
    sheet: Optional[str] = None
    encoding: Optional[str] = None
    encoding_note: Optional[str] = None
    delimiter: Optional[str] = None
    line_ending: Optional[str] = None
    has_header: bool = True
    records_in_file: int = 0                # data records (header and blank lines not counted)
    rows_loaded: int = 0
    rows_rejected: int = 0
    blank_lines: int = 0
    multiline_records: int = 0
    columns: Dict[str, Dict[str, Any]] = field(default_factory=dict)   # name -> {type, note}
    warnings: List[str] = field(default_factory=list)
    contract_checks: List[Dict[str, Any]] = field(default_factory=list)
    read_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def reconciles(self) -> bool:
        return self.records_in_file == self.rows_loaded + self.rows_rejected

    @property
    def contract_passed(self) -> bool:
        return all(c.get("passed") for c in self.contract_checks)

    def statement(self) -> str:
        """The completeness line shown first wherever the data is used."""
        s = (f"{self.records_in_file:,} records in file · {self.rows_loaded:,} loaded · "
             f"{self.rows_rejected:,} rejected")
        ties = [c for c in self.contract_checks if c.get("kind") == "control_total"]
        if ties:
            s += " · control totals " + ("tie" if all(c["passed"] for c in ties) else "DO NOT tie")
        return s

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Optional[Dict[str, Any]]) -> Optional["ImportReport"]:
        if not d:
            return None
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class ImportResult:
    frame: pl.DataFrame
    rejects: pl.DataFrame
    report: ImportReport

    def passes(self, tolerance: int = 0) -> bool:
        """Strict by default: no rejects, counts reconcile, contract met."""
        return (self.report.reconciles and self.report.rows_rejected <= tolerance
                and self.report.contract_passed)


def _empty_rejects() -> pl.DataFrame:
    return pl.DataFrame(schema=REJECT_SCHEMA)


# ---------------------------------------------------------------- decoding

_BOMS = [
    (b"\xef\xbb\xbf", "utf-8-sig", "UTF-8 (with byte-order mark)"),
    (b"\xff\xfe\x00\x00", "utf-32-le", "UTF-32"),
    (b"\x00\x00\xfe\xff", "utf-32-be", "UTF-32"),
    (b"\xff\xfe", "utf-16-le", "UTF-16"),
    (b"\xfe\xff", "utf-16-be", "UTF-16"),
]


def _line_of_offset(data: bytes, offset: int) -> int:
    return data.count(b"\n", 0, offset) + 1


def decode_bytes(data: bytes, encoding: Optional[str] = None) -> Tuple[str, str, Optional[str]]:
    """Decode strictly. Returns (text, encoding used, note)."""
    if encoding:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError as e:
            raise SafeImportError(
                f"The file is not valid {encoding}: byte 0x{data[e.start]:02x} on line "
                f"{_line_of_offset(data, e.start)} can't be read. Choose the file's real encoding.")
        except LookupError:
            raise SafeImportError(f"Unknown encoding: {encoding}")
        return text.lstrip("﻿"), encoding, None
    for bom, enc, label in _BOMS:
        if data.startswith(bom):
            try:
                return data[len(bom):].decode(enc.replace("-sig", "")), enc, label
            except UnicodeDecodeError as e:
                raise SafeImportError(f"The file starts as {label} but byte {e.start} can't be read.")
    try:
        return data.decode("utf-8"), "utf-8", None
    except UnicodeDecodeError as e:
        first_bad_line = _line_of_offset(data, e.start)
    try:
        return (data.decode("cp1252"), "cp1252",
                f"Not UTF-8 (first non-UTF-8 byte on line {first_bad_line}); read as Windows-1252. "
                f"Check accented characters, or choose the file's encoding.")
    except UnicodeDecodeError as e:
        raise SafeImportError(
            f"The file is neither UTF-8 nor Windows-1252 (byte 0x{data[e.start]:02x} on line "
            f"{_line_of_offset(data, e.start)}). Choose the file's encoding.")


# --------------------------------------------------------------- detection

def detect_line_ending(text: str) -> str:
    sample = text[:1 << 20]
    if "\r\n" in sample:
        return "\r\n"
    if "\n" in sample:
        return "\n"
    if "\r" in sample:
        return "\r"
    return "\n"


def _strip_quoted(s: str, quote: str = '"') -> str:
    q = re.escape(quote)
    return re.sub(f"{q}(?:[^{q}]|{q}{q})*{q}", "", s)


def detect_delimiter(lines: List[str], quote: str = '"') -> Optional[str]:
    """The delimiter that appears the same number of times (at least once)
    on most of the first non-blank lines, outside quoted values."""
    sample = [_strip_quoted(l, quote) for l in lines if l.strip()][:200]
    if not sample:
        return None
    best, best_score = None, 0.0
    for d in DELIMITERS:
        counts = [l.count(d) for l in sample]
        if not any(counts):
            continue
        mode = max(set(counts), key=counts.count)
        if mode == 0:
            continue
        score = counts.count(mode) / len(counts) + (0.001 * mode)
        if score > best_score:
            best, best_score = d, score
    if best is not None and best_score >= 0.5:
        return best
    return None


def _looks_numeric(v: str) -> bool:
    return bool(re.fullmatch(r"\s*[-+(]?[$€£]?\s*[\d.,]+\)?%?\s*", v or ""))


def detect_header(first: List[str], second: Optional[List[str]]) -> bool:
    """A first row of distinct, non-numeric labels is a header, unless the
    rows under it are text in the same places (then it's undecidable and a
    header is assumed, the common case)."""
    if not first or any(not c.strip() for c in first):
        return bool(first) and not all(_looks_numeric(c) for c in first if c.strip())
    if any(_looks_numeric(c) for c in first):
        return False
    return len(set(first)) == len(first) or second is None


def _unique_names(names: List[str]) -> Tuple[List[str], List[str]]:
    out, notes, seen = [], [], set()
    for i, n in enumerate(names):
        n2 = n.strip() or f"column_{i + 1}"
        if n2 != n:
            notes.append(f"Column {i + 1} header '{n}' read as '{n2}'.")
        base, k = n2, 2
        while n2 in seen:
            n2, k = f"{base}_{k}", k + 1
        if n2 != base:
            notes.append(f"Duplicate column name '{base}' renamed to '{n2}'.")
        seen.add(n2)
        out.append(n2)
    return out, notes


# --------------------------------------------------------------- the scan

def _record_regex(delim: str, quote: str) -> str:
    d, q = re.escape(delim), re.escape(quote)
    fld = f"(?:{q}(?:[^{q}]|{q}{q})*{q}|[^{q}{d}]*)"
    return f"^{fld}(?:{d}{fld})*$"


def _field_count(text: str, delim: str, quote: str) -> int:
    return _strip_quoted(text, quote).count(delim) + 1


def scan_records(text: str, delim: str, quote: str = '"', line_ending: Optional[str] = None):
    """Split text into records independently of the parser.

    Returns (records, blank_lines, total_lines). records is a DataFrame with
    one row per record: line (first physical line), last (last physical
    line), raw (its text), ok (well formed), reason (why not), fields
    (number of values). The common case is handled in bulk; only lines that
    aren't a record on their own are looked at one by one.
    """
    term = line_ending or detect_line_ending(text)
    lines = text.split(term)
    if lines and lines[-1] == "":
        lines.pop()
    total = len(lines)
    empty = pl.DataFrame(schema={"line": pl.Int64, "last": pl.Int64, "raw": pl.Utf8, "ok": pl.Boolean,
                                 "reason": pl.Utf8, "fields": pl.Int64})
    if total == 0:
        return empty, 0, 0

    pattern = _record_regex(delim, quote)
    q = re.escape(quote)
    quoted = f"{q}(?:[^{q}]|{q}{q})*{q}"
    df = pl.DataFrame({"raw": pl.Series(lines, dtype=pl.Utf8)}).with_row_index("idx")
    df = df.with_columns(
        blank=pl.col("raw").str.strip_chars().str.len_chars() == 0,
        ok=pl.col("raw").str.contains(pattern),
    )
    blanks = int(df["blank"].sum())
    problems = df.filter(~pl.col("blank") & ~pl.col("ok"))["idx"].to_list()

    # One by one: a line that isn't a record on its own is joined with the
    # following lines only while that makes a well-formed record (a quoted
    # value containing line breaks); otherwise it alone is rejected.
    rx = re.compile(pattern, re.S)
    consumed = set()
    overrides = {}          # idx -> (last_idx, raw, ok, reason)
    for i in problems:
        if i in consumed:
            continue
        joined, taken = lines[i], None
        for j in range(i + 1, min(total, i + MAX_JOIN_LINES)):
            joined = joined + term + lines[j]
            if rx.match(joined):
                taken = j
                break
        if taken is not None:
            overrides[i] = (taken, joined, True, None)
            consumed.update(range(i + 1, taken + 1))
        else:
            n_q = lines[i].count(quote)
            reason = ("unclosed quote" if n_q % 2 == 1
                      else "quote inside a value (values containing quotes must be quoted, with quotes doubled)")
            overrides[i] = (i, lines[i], False, reason)

    keep = ~pl.col("blank")
    if consumed:
        keep = keep & ~pl.col("idx").is_in(list(consumed))
    recs = df.filter(keep).with_columns(last=pl.col("idx"), reason=pl.lit(None, dtype=pl.Utf8))
    if overrides:
        o = pl.DataFrame({
            "idx": list(overrides), "last_o": [v[0] for v in overrides.values()],
            "raw_o": [v[1] for v in overrides.values()], "ok_o": [v[2] for v in overrides.values()],
            "reason_o": [v[3] for v in overrides.values()],
        }, schema={"idx": pl.UInt32, "last_o": pl.Int64, "raw_o": pl.Utf8, "ok_o": pl.Boolean, "reason_o": pl.Utf8})
        recs = (recs.join(o, on="idx", how="left")
                .with_columns(last=pl.coalesce("last_o", pl.col("last").cast(pl.Int64)),
                              raw=pl.coalesce("raw_o", "raw"), ok=pl.coalesce("ok_o", "ok"),
                              reason=pl.coalesce("reason_o", "reason"))
                .drop("last_o", "raw_o", "ok_o", "reason_o"))
    recs = recs.with_columns(
        line=pl.col("idx").cast(pl.Int64) + 1,
        last=pl.col("last").cast(pl.Int64) + 1,
        fields=pl.when(pl.col("ok"))
        .then(pl.col("raw").str.replace_all(quoted, "").str.count_matches(re.escape(delim)) + 1)
        .otherwise(None).cast(pl.Int64),
    ).select("line", "last", "raw", "ok", "reason", "fields").sort("line")
    return recs, blanks, total


def _split_fields(raw: str, delim: str, quote: str) -> List[str]:
    return next(csv.reader([raw], delimiter=delim, quotechar=quote, doublequote=True, strict=False), [])


# ------------------------------------------------------------ type inference

_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y/%m/%d",
                 "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%b %d, %Y", "%Y%m%d"]
_DATETIME_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S",
                     "%m/%d/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M", "%Y-%m-%dT%H:%M:%S%.f",
                     "%Y-%m-%d %H:%M:%S%.f"]
_DAY_MONTH_PAIRS = {("%d/%m/%Y", "%m/%d/%Y"), ("%d-%m-%Y", "%m-%d-%Y"),
                    ("%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S"), ("%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M")}


def _example(values: pl.Series, lines: Optional[pl.Series], mask: pl.Series, n: int = 1) -> str:
    idx = [i for i, m in enumerate(mask.to_list()) if m][:n]
    parts = []
    for i in idx:
        v = values[i]
        where = f" on line {lines[i]}" if lines is not None else ""
        parts.append(f"'{v}'{where}")
    return ", ".join(parts)


def _try_formats(v: pl.Series, formats: List[str], to_datetime: bool) -> List[str]:
    ok = []
    for f in formats:
        try:
            conv = v.str.to_datetime(f, strict=False) if to_datetime else v.str.to_date(f, strict=False)
        except Exception:
            continue
        if conv.null_count() == 0:
            ok.append(f)
    return ok


NUMERIC_TYPES = {"number", "integer", "decimal"}


def convert_column(s: pl.Series, kind: str, fmt: Optional[str] = None) -> pl.Series:
    """Convert a text column to `kind` (number | integer | date | datetime |
    boolean | text). Values that can't convert become null: callers compare
    null counts to find (and reject) them, so nothing is lost silently."""
    t = s.str.strip_chars()
    if kind == "text":
        return s
    if kind == "integer":
        return t.str.replace_all(",", "", literal=True).cast(pl.Int64, strict=False).alias(s.name)
    if kind in ("number", "decimal"):
        from .numeric_parsing import clean_numeric_series
        return clean_numeric_series(t).alias(s.name)
    if kind == "date":
        if fmt:
            return t.str.to_date(fmt, strict=False).alias(s.name)
        for f in _DATE_FORMATS:
            out = t.str.to_date(f, strict=False)
            if out.null_count() == t.null_count():
                return out.alias(s.name)
        return t.str.to_date(_DATE_FORMATS[0], strict=False).alias(s.name)
    if kind == "datetime":
        if fmt:
            return t.str.to_datetime(fmt, strict=False).alias(s.name)
        for f in _DATETIME_FORMATS:
            out = t.str.to_datetime(f, strict=False)
            if out.null_count() == t.null_count():
                return out.alias(s.name)
        return t.str.to_datetime(_DATETIME_FORMATS[0], strict=False).alias(s.name)
    if kind == "boolean":
        return (pl.DataFrame({"v": t.str.to_lowercase()})
                .select(pl.when(pl.col("v").is_in(["true", "yes", "y", "1"])).then(True)
                        .when(pl.col("v").is_in(["false", "no", "n", "0"])).then(False)
                        .otherwise(None).alias(s.name))
                .to_series())
    raise ValueError(f"Unknown column type: {kind}")


def looks_date_full(t: pl.Series) -> pl.Series:
    """True where a value reads as a date in the most common format of the column."""
    best = None
    for f in _DATE_FORMATS:
        ok = t.str.to_date(f, strict=False).is_not_null()
        if best is None or ok.sum() > best.sum():
            best = ok
    return best


# Whole-number columns named like these are identifiers (account 1000,
# voucher 4471), kept as text so they aren't summed or shown as "1,000".
_IDENTIFIER_NAME = re.compile(r"(?i)(^|[\s_\-.])(code|id|no|nr|num|number|ref|reference|account|acct|a/c|gl|tin|vat_?no|"
                              r"invoice|inv|voucher|document|doc|cheque|serial|sku|customer|vendor|supplier|"
                              r"employee|emp|cost_?centre|cost_?center|entity|company)s?($|[\s_\-.])")


def infer_column(s: pl.Series, lines: Optional[pl.Series] = None) -> Tuple[pl.Series, str, Optional[str]]:
    """Infer one text column's type without losing any value.
    Returns (converted series, type name, note)."""
    t = s.str.strip_chars()
    present = t.is_not_null() & (t.str.len_chars() > 0)
    v = t.filter(present)
    if v.len() == 0:
        return s, "text", None

    # Candidate types are tried on a spread-out sample first; only a type
    # every sampled value fits is then checked against the whole column.
    smp = v.gather_every(max(1, v.len() // 2000))

    lead_zero = t.str.contains(r"^[+-]?0\d+$")
    if v.str.contains(r"^[+-]?0\d+$").any():
        ex = _example(t, lines, present & lead_zero)
        return s, "text", f"kept as text: values with leading zeros (e.g. {ex})"

    if smp.str.contains(r"^[+-]?\d+$").all() and v.str.contains(r"^[+-]?\d+$").all():
        if v.str.replace(r"^[+-]", "").str.len_chars().max() > MAX_INT_DIGITS:
            return s, "text", f"kept as text: numbers longer than {MAX_INT_DIGITS} digits look like IDs"
        if _IDENTIFIER_NAME.search(s.name or ""):
            return s, "text", "kept as text: the column name says these are codes or IDs, not amounts"
        out = t.cast(pl.Int64, strict=False)
        return out.alias(s.name), "integer", None

    plain_num = r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$"
    if smp.str.contains(plain_num).all() and v.str.contains(plain_num).all():
        return t.cast(pl.Float64, strict=False).alias(s.name), "number", None

    if smp.str.to_lowercase().is_in(["true", "false"]).all() and v.str.to_lowercase().is_in(["true", "false"]).all():
        return (t.str.to_lowercase() == "true").alias(s.name), "boolean", None

    # Formatted numbers: thousands separators, currency, (negatives), %.
    from .numeric_parsing import clean_numeric_series
    smp_nums = clean_numeric_series(smp)
    numeric_share = 1 - smp_nums.null_count() / smp.len()
    if smp_nums.null_count() == 0 and clean_numeric_series(v).null_count() == 0:
        if v.str.contains(r"^[+-]?\d{1,3},\d{3}$").all():
            ex = _example(t, lines, present)
            return s, "text", (f"kept as text: values like {ex} could be thousands or decimals; "
                               "set the type in the data contract")
        return clean_numeric_series(t).alias(s.name), "number", \
            "read as numbers after removing thousands separators, currency signs or brackets"

    # Dates and date-times: one format must read every value.
    looks_date = smp.str.contains(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}[ -][A-Za-z]{3}|^\d{8}$")
    if looks_date.mean() > 0.5:
        for formats, to_dt, name in ((_DATETIME_FORMATS, True, "datetime"), (_DATE_FORMATS, False, "date")):
            ok = _try_formats(v, _try_formats(smp, formats, to_dt), to_dt)
            if name == "date":
                ok = [f for f in ok if f != "%Y%m%d" or v.str.len_chars().eq(8).all()]
            if len(ok) == 1 or (len(ok) > 1 and not any((a in ok and b in ok) for a, b in _DAY_MONTH_PAIRS)):
                f = ok[0]
                out = t.str.to_datetime(f, strict=False) if to_dt else t.str.to_date(f, strict=False)
                return out.alias(s.name), name, None
            if len(ok) > 1:
                return s, "text", ("kept as text: dates could be day-first or month-first "
                                   f"(e.g. {_example(t, lines, present)}); set the format in the data contract")
        ex = _example(t, lines, present & ~looks_date_full(t))
        return s, "text", f"kept as text: dates in more than one format, or some values aren't dates (e.g. {ex})"

    if numeric_share >= 0.8:
        bad_mask = present & clean_numeric_series(t).is_null()
        n_bad = int(bad_mask.sum())
        return s, "text", (f"kept as text: {n_bad:,} value{'s' if n_bad != 1 else ''} "
                           f"{'are' if n_bad != 1 else 'is'} not numbers (e.g. {_example(t, lines, bad_mask)})")
    return s, "text", None


def infer_types(df: pl.DataFrame, lines: Optional[pl.Series] = None,
                skip: Optional[set] = None) -> Tuple[pl.DataFrame, Dict[str, Dict[str, Any]]]:
    """Infer every text column's type. Integrity check: each converted
    column has exactly as many values as it had non-empty text values."""
    out, info = [], {}
    for name in df.columns:
        col = df[name]
        if (skip and name in skip) or col.dtype != pl.Utf8:
            out.append(col)
            info[name] = {"type": _type_name(col.dtype), "note": None}
            continue
        conv, kind, note = infer_column(col, lines)
        if kind != "text":
            had = int((col.is_not_null() & (col.str.strip_chars().str.len_chars() > 0)).sum())
            if had != conv.len() - conv.null_count():
                raise ImportIntegrityError(f"Column '{name}' would lose values converting to {kind}; kept as text.")
        out.append(conv)
        info[name] = {"type": kind, "note": note}
    return pl.DataFrame(out), info


def _type_name(dtype) -> str:
    if dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
        return "integer"
    if dtype.is_numeric():
        return "number"
    if dtype == pl.Date:
        return "date"
    if isinstance(dtype, pl.Datetime) or dtype == pl.Datetime:
        return "datetime"
    if dtype == pl.Boolean:
        return "boolean"
    return "text"


# ----------------------------------------------------------- delimited text

def read_delimited(path: str, *, encoding: Optional[str] = None, delimiter: Optional[str] = None,
                   has_header: Optional[bool] = None, quote: str = '"', infer: bool = True,
                   contract: Optional[Dict[str, Any]] = None, file_kind: str = "csv") -> ImportResult:
    """Read a delimited text file safely. Never raises for bad records:
    they are in result.rejects. Raises SafeImportError when the file as a
    whole can't be read (encoding, no delimiter, parser disagreement)."""
    p = Path(path)
    contract = contract or {}
    encoding = encoding or contract.get("encoding")
    delimiter = delimiter or contract.get("delimiter")
    if has_header is None:
        has_header = contract.get("has_header")

    data = p.read_bytes()
    text, enc, enc_note = decode_bytes(data, encoding)
    term = detect_line_ending(text)
    report = ImportReport(file_name=p.name, file_kind=file_kind, encoding=enc, encoding_note=enc_note,
                          line_ending={"\r\n": "CRLF", "\n": "LF", "\r": "CR"}[term])
    if enc_note:
        report.warnings.append(enc_note)
    if "\x00" in text[:65536]:
        raise SafeImportError(f"{p.name} contains NUL bytes: it may be UTF-16 without a byte-order mark, "
                              f"or not a text file. Choose its encoding.")

    head_lines = [l for l in text[:1 << 20].split(term)[:400]]
    if not delimiter:
        delimiter = detect_delimiter(head_lines, quote)
        if delimiter is None:
            if len([l for l in head_lines if l.strip()]) <= 1:
                delimiter = ","
            else:
                raise SafeImportError(f"No delimiter found in {p.name} (looked for comma, tab, semicolon, pipe). "
                                      f"It may be a fixed-width file.")
    report.delimiter = delimiter

    records, blanks, total_lines = scan_records(text, delimiter, quote, term)
    report.blank_lines = blanks
    if records.height == 0:
        report.has_header = bool(has_header) if has_header is not None else False
        return ImportResult(pl.DataFrame(), _empty_rejects(), report)

    # Header
    first = records.row(0, named=True)
    first_fields = _split_fields(first["raw"], delimiter, quote) if first["ok"] else []
    second = records.row(1, named=True) if records.height > 1 else None
    second_fields = _split_fields(second["raw"], delimiter, quote) if second and second["ok"] else None
    if has_header is None:
        has_header = first["ok"] and detect_header(first_fields, second_fields)
    report.has_header = bool(has_header)
    if has_header:
        if not first["ok"]:
            raise SafeImportError(f"The header row (line {first['line']}) of {p.name} is malformed: {first['reason']}.")
        names, notes = _unique_names(first_fields)
        report.warnings.extend(notes)
        data_records = records.slice(1)
    else:
        width = int(records["fields"].max() or 1)
        names = [f"column_{i + 1}" for i in range(width)]
        data_records = records
    expected = len(names)
    if contract.get("columns"):
        want = [c["name"] for c in contract["columns"]]
        if not has_header:
            names = want + names[len(want):]
            expected = len(want)

    trailer = r"(?i)^\s*(T|TRL|TRAILER|TOTAL|TOTALS|EOF|END)\b"
    data_records = data_records.with_columns(
        reason=pl.when(~pl.col("ok")).then(pl.col("reason"))
        .when(pl.col("fields") != expected)
        .then(pl.format("has {} values, expected " + str(expected), pl.col("fields"))
              + pl.when(pl.col("raw").str.contains(trailer))
              .then(pl.lit(" (looks like a trailer or total line)")).otherwise(pl.lit("")))
        .otherwise(None)
    )
    good = data_records.filter(pl.col("reason").is_null())
    bad = data_records.filter(pl.col("reason").is_not_null())
    good_text = good["raw"].to_list()
    good_lines = good["line"].to_list()
    multiline = int((good["last"] > good["line"]).sum())
    report.multiline_records = multiline
    if multiline:
        report.warnings.append(f"{multiline:,} record{'s' if multiline != 1 else ''} contain line breaks inside quoted values.")

    report.records_in_file = data_records.height
    rejects = bad.select("line", "raw", "reason") if bad.height else _empty_rejects()

    # Parse the good records, all as text. The parser must agree with the scan.
    if good_text:
        header_line = delimiter.join('"' + n.replace('"', '""') + '"' for n in names)
        payload = (header_line + term + term.join(good_text) + term).encode("utf-8")
        try:
            frame = pl.read_csv(io.BytesIO(payload), separator=delimiter, quote_char=quote,
                                has_header=True, infer_schema=False, eol_char="\n",
                                truncate_ragged_lines=False)
        except Exception as e:
            raise ImportIntegrityError(f"The parser could not read records the scan accepted: {e}")
        if term == "\r\n":
            frame = frame.with_columns(pl.col(c).str.strip_suffix("\r") for c in frame.columns[-1:])
        if frame.height != len(good_text):
            raise ImportIntegrityError(
                f"Record count mismatch in {p.name}: the independent scan found {len(good_text):,} good records "
                f"but the parser returned {frame.height:,} rows. Nothing was loaded.")
    else:
        frame = pl.DataFrame({n: pl.Series(n, [], dtype=pl.Utf8) for n in names})

    line_no = pl.Series("line", good_lines, dtype=pl.Int64)
    frame, type_rejects = _apply_contract_types(frame, line_no, contract, report, good_text)
    if type_rejects is not None and type_rejects.height:
        rejects = pl.concat([rejects, type_rejects]).sort("line")

    if infer:
        skip = {c["name"] for c in contract.get("columns", []) if c.get("type")}
        kept_lines = line_no if type_rejects is None or not type_rejects.height else \
            line_no.filter(~line_no.is_in(type_rejects["line"].to_list()))
        frame, info = infer_types(frame, kept_lines, skip)
        for k, v in info.items():
            report.columns.setdefault(k, v)
        for k, v in info.items():
            if v.get("note"):
                report.warnings.append(f"{k}: {v['note']}")
    else:
        for c in frame.columns:
            report.columns.setdefault(c, {"type": "text", "note": None})

    report.rows_loaded = frame.height
    report.rows_rejected = rejects.height
    if not report.reconciles:
        raise ImportIntegrityError(
            f"{p.name}: {report.records_in_file:,} records but {report.rows_loaded:,} loaded and "
            f"{report.rows_rejected:,} rejected. Nothing was loaded.")
    check_contract(frame, report, contract)
    return ImportResult(frame, rejects, report)


def _apply_contract_types(frame, line_no, contract, report, raw_texts):
    """Columns the contract types are converted strictly: a value that does
    not convert puts its whole row in the rejects, with the reason."""
    cols = [c for c in contract.get("columns", []) if c.get("type") and c["name"] in frame.columns]
    if not cols or frame.height == 0:
        return frame, None
    bad_reason = [None] * frame.height
    converted = {}
    for c in cols:
        s = frame[c["name"]]
        conv = convert_column(s, c["type"], c.get("format"))
        present = s.is_not_null() & (s.str.strip_chars().str.len_chars() > 0)
        failed = (present & conv.is_null()).to_list()
        for i, f in enumerate(failed):
            if f and bad_reason[i] is None:
                bad_reason[i] = f"{c['name']}: '{s[i]}' is not a{'n' if c['type'][0] in 'aeiou' else ''} {c['type']}"
        converted[c["name"]] = conv
        report.columns[c["name"]] = {"type": c["type"], "note": "type set by the data contract"}
    frame = frame.with_columns(*converted.values())
    mask = pl.Series([r is not None for r in bad_reason])
    if not mask.any():
        return frame, None
    idx = [i for i, r in enumerate(bad_reason) if r]
    rej = pl.DataFrame({"line": [line_no[i] for i in idx], "raw": [raw_texts[i] for i in idx],
                        "reason": [bad_reason[i] for i in idx]}, schema=REJECT_SCHEMA)
    return frame.filter(~mask), rej


# ----------------------------------------------------------------- contracts

def check_contract(frame: pl.DataFrame, report: ImportReport, contract: Optional[Dict[str, Any]]) -> None:
    """Record each contract check in report.contract_checks."""
    if not contract:
        return
    checks = report.contract_checks
    cols = contract.get("columns") or []
    if cols:
        want = [c["name"] for c in cols]
        missing = [c for c in want if c not in frame.columns]
        checks.append({"kind": "columns", "name": "Expected columns present", "passed": not missing,
                       "detail": f"missing: {', '.join(missing)}" if missing else f"{len(want)} columns"})
        if not contract.get("allow_extra_columns", True):
            extra = [c for c in frame.columns if c not in want]
            checks.append({"kind": "columns", "name": "No unexpected columns", "passed": not extra,
                           "detail": f"unexpected: {', '.join(extra)}" if extra else "none"})
        for c in cols:
            if c.get("type") and c["name"] in frame.columns and not c.get("_checked_by_conversion"):
                got = report.columns.get(c["name"], {}).get("type") or _type_name(frame[c["name"]].dtype)
                ok = got == c["type"] or (c["type"] in NUMERIC_TYPES and got in NUMERIC_TYPES)
                checks.append({"kind": "type", "name": f"{c['name']} is {c['type']}", "passed": ok,
                               "detail": f"read as {got}"})
            if c.get("required") and c["name"] in frame.columns:
                nulls = frame[c["name"]].null_count()
                checks.append({"kind": "required", "name": f"{c['name']} has no blanks", "passed": nulls == 0,
                               "detail": f"{nulls:,} blank"})
    tol = float(contract.get("tolerance", 0.005))
    if contract.get("row_count") is not None:
        want = int(contract["row_count"])
        got = report.records_in_file
        checks.append({"kind": "control_total", "name": "Record count", "passed": got == want,
                       "expected": want, "actual": got,
                       "detail": f"expected {want:,}, file has {got:,}"})
    for col, want in (contract.get("sums") or {}).items():
        if col not in frame.columns:
            checks.append({"kind": "control_total", "name": f"Total of {col}", "passed": False,
                           "expected": want, "actual": None, "detail": "column not found"})
            continue
        s = frame[col]
        if not s.dtype.is_numeric():
            from .numeric_parsing import clean_numeric_series
            s = clean_numeric_series(s)
        got = float(s.sum() or 0)
        ok = abs(got - float(want)) <= tol
        note = "" if ok or report.rows_rejected == 0 else f" ({report.rows_rejected:,} rejected rows not included)"
        checks.append({"kind": "control_total", "name": f"Total of {col}", "passed": ok,
                       "expected": float(want), "actual": got,
                       "detail": f"expected {float(want):,.2f}, loaded rows total {got:,.2f}{note}"})


# --------------------------------------------------------------- other kinds

def _excel_counts(path: Path, sheet: Optional[str]) -> Tuple[int, Dict[int, int], List[str]]:
    """Independent count of non-empty data rows (after the header row) and
    non-empty cells per column position, straight from the workbook."""
    if path.suffix.lower() == ".xls":
        import xlrd
        wb = xlrd.open_workbook(str(path))
        sh = wb.sheet_by_name(sheet) if sheet else wb.sheet_by_index(0)
        rows = [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
    else:
        import openpyxl
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
    header, count, per_col = None, 0, {}
    for row in rows:
        cells = ["" if v is None else str(v) for v in row]
        if not any(c.strip() for c in cells):
            continue
        if header is None:
            header = cells
            continue
        count += 1
        for i, c in enumerate(cells):
            if c.strip():
                per_col[i] = per_col.get(i, 0) + 1
    if path.suffix.lower() != ".xls":
        wb.close()
    return count, per_col, header or []


def read_excel(path: str, sheet: Optional[str] = None, contract: Optional[Dict[str, Any]] = None) -> ImportResult:
    p = Path(path)
    report = ImportReport(file_name=p.name, file_kind="excel", sheet=sheet)
    kwargs = {"sheet_name": sheet} if sheet else {}
    try:
        frame = pl.read_excel(p, infer_schema_length=None, **kwargs)
    except Exception:
        from .data_processor import LegacyDataProcessor
        frame = LegacyDataProcessor()._read_file_impl(str(p), sheet)
    frame = frame.rename({c: c.strip() for c in frame.columns if c != c.strip()})
    count, per_col, header = _excel_counts(p, sheet)
    report.records_in_file = count
    report.rows_loaded = frame.height
    if frame.height != count:
        raise ImportIntegrityError(
            f"{p.name}: the workbook has {count:,} non-empty rows under the header but {frame.height:,} "
            f"were read. Nothing was loaded.")
    def lost_columns(f):
        out = {}
        for i, name in enumerate(f.columns):
            s = f[name]
            filled = s.len() - s.null_count()
            if s.dtype == pl.Utf8:
                filled -= int((s.str.strip_chars().str.len_chars() == 0).sum())
            if filled < per_col.get(i, 0):
                out[name] = per_col[i] - filled
        return out

    lost = lost_columns(frame)
    notes = {}
    if lost:
        # The reader blanked values that didn't fit the type it chose (e.g.
        # "N/A" in a column of numbers). Read those columns as text instead
        # and let the safe type inference decide, so nothing is lost.
        frame = pl.read_excel(p, infer_schema_length=None,
                              schema_overrides={c: pl.Utf8 for c in lost}, **kwargs)
        frame = frame.rename({c: c.strip() for c in frame.columns if c != c.strip()})
        still = lost_columns(frame)
        if still:
            raise ImportIntegrityError(
                f"{p.name}: values would be lost reading "
                f"{', '.join(f'{k} ({v:,} values)' for k, v in still.items())}. Nothing was loaded.")
        for name in lost:
            conv, kind, note = infer_column(frame[name].str.replace(r"\.0$", ""))
            if kind != "text":   # keep text values exactly as the workbook had them
                frame = frame.with_columns(conv.alias(name))
            notes[name] = note
    for c in frame.columns:
        report.columns[c] = {"type": _type_name(frame[c].dtype), "note": notes.get(c)}
        if notes.get(c):
            report.warnings.append(f"{c}: {notes[c]}")
    check_contract(frame, report, contract)
    return ImportResult(frame, _empty_rejects(), report)


def read_parquet(path: str, contract: Optional[Dict[str, Any]] = None) -> ImportResult:
    import pyarrow.parquet as pq
    p = Path(path)
    frame = pl.read_parquet(p)
    n = pq.ParquetFile(p).metadata.num_rows
    report = ImportReport(file_name=p.name, file_kind="parquet", records_in_file=n, rows_loaded=frame.height)
    if n != frame.height:
        raise ImportIntegrityError(f"{p.name}: file says {n:,} rows, {frame.height:,} read.")
    for c in frame.columns:
        report.columns[c] = {"type": _type_name(frame[c].dtype), "note": None}
    check_contract(frame, report, contract)
    return ImportResult(frame, _empty_rejects(), report)


def read_json(path: str, contract: Optional[Dict[str, Any]] = None) -> ImportResult:
    import json
    p = Path(path)
    text, enc, note = decode_bytes(p.read_bytes())
    stripped = text.lstrip()
    if stripped.startswith("["):
        records = json.loads(text)
        n = len(records)
        frame = pl.read_json(io.BytesIO(text.encode("utf-8")), infer_schema_length=None)
    else:
        lines = [l for l in text.splitlines() if l.strip()]
        n = len(lines)
        frame = pl.read_ndjson(io.BytesIO(text.encode("utf-8")), infer_schema_length=None)
    report = ImportReport(file_name=p.name, file_kind="json", encoding=enc, encoding_note=note,
                          records_in_file=n, rows_loaded=frame.height)
    if n != frame.height:
        raise ImportIntegrityError(f"{p.name}: {n:,} records in the file, {frame.height:,} read.")
    for c in frame.columns:
        report.columns[c] = {"type": _type_name(frame[c].dtype), "note": None}
    check_contract(frame, report, contract)
    return ImportResult(frame, _empty_rejects(), report)


def read_fixed_width(path: str, contract: Optional[Dict[str, Any]] = None) -> ImportResult:
    """Legacy fixed-width text. Columns are inferred from alignment, so the
    report says to check them; every non-blank line must become a row."""
    from .data_processor import LegacyDataProcessor
    p = Path(path)
    text, enc, note = decode_bytes(p.read_bytes())
    lines = [l for l in text.splitlines() if l.strip()]
    frame = LegacyDataProcessor().read_fixed_width_file(str(p))
    report = ImportReport(file_name=p.name, file_kind="fixed_width", encoding=enc, encoding_note=note,
                          records_in_file=max(len(lines) - 1, 0), rows_loaded=frame.height)
    report.warnings.append("Fixed-width file: columns were inferred from the alignment. Check them.")
    if not report.reconciles:
        raise ImportIntegrityError(f"{p.name}: {report.records_in_file:,} data lines but {frame.height:,} rows read.")
    for c in frame.columns:
        report.columns[c] = {"type": _type_name(frame[c].dtype), "note": None}
    check_contract(frame, report, contract)
    return ImportResult(frame, _empty_rejects(), report)


# ------------------------------------------------------------------ dispatch

def safe_read(path: str, sheet: Optional[str] = None, contract: Optional[Dict[str, Any]] = None,
              **options) -> ImportResult:
    """Read any supported file with full accounting. Bad records are in
    result.rejects; check result.passes(tolerance) before using the data."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".csv", ".tsv"):
        if ext == ".tsv":
            options.setdefault("delimiter", "\t")
        return read_delimited(str(p), contract=contract, file_kind="csv", **options)
    if ext in (".txt", ".dat"):
        try:
            return read_delimited(str(p), contract=contract, file_kind="text", **options)
        except SafeImportError as e:
            if "No delimiter found" not in str(e):
                raise
            return read_fixed_width(str(p), contract)
    if ext in (".xlsx", ".xls", ".xlsm"):
        return read_excel(str(p), sheet, contract)
    if ext == ".parquet":
        return read_parquet(str(p), contract)
    if ext in (".json", ".jsonl", ".ndjson"):
        return read_json(str(p), contract)
    raise SafeImportError(f"Unsupported file type: {ext}")
