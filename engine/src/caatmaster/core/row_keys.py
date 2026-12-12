"""Stable row keys.

A finding has to point at the same row after a refresh, a re-sort, or a
re-run on next period's file, so a review decision ("cleared", "exception")
stays attached to the transaction it was made on. A row position cannot do
that; a key built from the row's own values can.

row_keys(df) gives each row a 16-hex-character key from the values in
`key_columns` (default: every column). Identical rows get the same base hash,
so the n-th repeat of a row gets "#n" appended (the first has no suffix): two
identical journal lines stay two findings, and adding a third duplicate does
not change the first two keys.

The key uses BLAKE2b over a fixed text encoding of the values, never Polars'
own hash, which can change between Polars versions.
"""
from hashlib import blake2b
from typing import Iterable, Optional

import polars as pl

_SEP = "\x1f"     # unit separator between values
_NULL = "\x00"    # marks a missing value, distinct from an empty string


def row_keys(df: pl.DataFrame, key_columns: Optional[Iterable[str]] = None) -> pl.Series:
    cols = list(key_columns) if key_columns is not None else list(df.columns)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise KeyError(f"Key columns not in the data: {', '.join(missing)}")
    if df.height == 0:
        return pl.Series("row_key", [], dtype=pl.Utf8)
    if not cols:
        raise ValueError("At least one key column is needed")

    text = df.select(
        pl.concat_str(
            [pl.col(c).cast(pl.Utf8, strict=False).fill_null(_NULL) for c in cols],
            separator=_SEP,
        ).alias("t")
    ).to_series()

    seen: dict = {}
    keys = []
    for value in text:
        h = blake2b(value.encode("utf-8"), digest_size=8).hexdigest()
        n = seen.get(h, 0)
        seen[h] = n + 1
        keys.append(h if n == 0 else f"{h}#{n}")
    return pl.Series("row_key", keys, dtype=pl.Utf8)


def with_row_keys(df: pl.DataFrame, key_columns: Optional[Iterable[str]] = None,
                  name: str = "row_key") -> pl.DataFrame:
    """df with its row keys added as the first column."""
    return df.with_columns(row_keys(df, key_columns).alias(name)).select([name, *df.columns])
