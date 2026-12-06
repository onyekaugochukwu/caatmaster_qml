"""Qt models that expose Polars data to QML.

PolarsTableModel reads cells on demand (TableView only asks for visible
cells), so a frame with hundreds of thousands of rows scrolls smoothly
without copying it into Qt.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import polars as pl
from PySide6.QtCore import (QAbstractListModel, QAbstractTableModel, QByteArray, QModelIndex,
                            Qt, Property, Signal, Slot)

DISPLAY = Qt.DisplayRole
ALIGN_RIGHT = Qt.UserRole + 1   # bool: numbers align right
TONE = Qt.UserRole + 2          # "", "negative", "empty", "flag"
HIGHLIGHT = Qt.UserRole + 3     # bool: column is newly created / highlighted


def format_value(value: Any, numeric: bool) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if numeric and isinstance(value, (int, float)):
        if isinstance(value, float):
            if math.isnan(value):
                return "NaN"
            return f"{value:,.2f}" if abs(value) < 1e15 else f"{value:.6g}"
        return f"{value:,}"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%d %b %Y")
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    return str(value)


class PolarsTableModel(QAbstractTableModel):
    frameChanged = Signal()

    def __init__(self, df: Optional[pl.DataFrame] = None, parent=None):
        super().__init__(parent)
        self._df = df if df is not None else pl.DataFrame()
        self._numeric: List[bool] = []
        self._highlight: set = set()
        self._cache: Dict[int, tuple] = {}
        self._reindex()

    def _reindex(self):
        self._numeric = [dt.is_numeric() for dt in self._df.dtypes]
        self._cache = {}

    def set_frame(self, df: pl.DataFrame, highlight: Optional[List[str]] = None):
        self.beginResetModel()
        self._df = df
        self._highlight = set(highlight or [])
        self._reindex()
        self.endResetModel()
        self.frameChanged.emit()

    @property
    def frame(self) -> pl.DataFrame:
        return self._df

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._df.height

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._df.width

    def _row(self, r: int) -> tuple:
        row = self._cache.get(r)
        if row is None:
            if len(self._cache) > 4000:
                self._cache.clear()
            row = self._df.row(r)
            self._cache[r] = row
        return row

    def data(self, index: QModelIndex, role=DISPLAY):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        value = self._row(r)[c]
        numeric = self._numeric[c]
        if role == DISPLAY:
            return format_value(value, numeric)
        if role == ALIGN_RIGHT:
            return bool(numeric)
        if role == TONE:
            if value is None:
                return "empty"
            if numeric and isinstance(value, (int, float)) and value < 0:
                return "negative"
            if isinstance(value, str) and value in ("SoD", "Near limit"):
                return "flag"
            return ""
        if role == HIGHLIGHT:
            return self._df.columns[c] in self._highlight
        return None

    def headerData(self, section, orientation, role=DISPLAY):
        if role != DISPLAY:
            return None
        if orientation == Qt.Horizontal:
            return self._df.columns[section] if section < self._df.width else None
        return f"{section + 1:,}"

    def roleNames(self):
        return {DISPLAY: QByteArray(b"display"), ALIGN_RIGHT: QByteArray(b"alignRight"),
                TONE: QByteArray(b"tone"), HIGHLIGHT: QByteArray(b"highlight")}


def _kind(dtype) -> tuple:
    if dtype == pl.Boolean:
        return ("T/F", "bool")
    if dtype.is_integer():
        return ("123", "num")
    if dtype.is_numeric():
        return ("1.2", "num")
    if dtype in (pl.Date, pl.Datetime) or isinstance(dtype, pl.Datetime):
        return ("Date", "date")
    return ("Abc", "text")


def column_profiles(df: pl.DataFrame, highlight: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    out = []
    n = max(df.height, 1)
    hl = set(highlight or [])
    for name, dtype in df.schema.items():
        col = df[name]
        empty = col.null_count()
        if dtype == pl.Utf8:
            empty += int((col.str.strip_chars() == "").sum() or 0)
        badge, kind = _kind(dtype)
        distinct = col.n_unique()
        if empty:
            note = f"{empty:,} empty"
        elif distinct == n:
            note = "all unique"
        else:
            note = f"{distinct:,} distinct"
        out.append({"name": name, "badge": badge, "kind": kind, "valid": 1 - empty / n,
                    "note": note, "warn": empty > 0, "isNew": name in hl})
    return out


class DictListModel(QAbstractListModel):
    """A list of dicts with fixed keys, exposed to QML by key name."""

    def __init__(self, keys: List[str], parent=None):
        super().__init__(parent)
        self._keys = keys
        self._items: List[Dict[str, Any]] = []

    def set_items(self, items: List[Dict[str, Any]]):
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()

    @property
    def items(self) -> List[Dict[str, Any]]:
        return self._items

    def append(self, item: Dict[str, Any]):
        n = len(self._items)
        self.beginInsertRows(QModelIndex(), n, n)
        self._items.append(item)
        self.endInsertRows()

    def update_row(self, row: int, **changes):
        self._items[row] = {**self._items[row], **changes}
        ix = self.index(row, 0)
        self.dataChanged.emit(ix, ix)

    def remove_row(self, row: int):
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._items[row]
        self.endRemoveRows()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        key_index = role - Qt.UserRole - 1
        if 0 <= key_index < len(self._keys):
            return self._items[index.row()].get(self._keys[key_index])
        return None

    def roleNames(self):
        return {Qt.UserRole + 1 + i: QByteArray(k.encode()) for i, k in enumerate(self._keys)}

    @Slot(int, result="QVariantMap")
    def get(self, row: int):
        return self._items[row] if 0 <= row < len(self._items) else {}

    countChanged = Signal()

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._items)


def numeric_kind(dtype) -> str:
    """'num', 'date', 'bool' or 'text' — how the UI should treat a column."""
    return _kind(dtype)[1]
