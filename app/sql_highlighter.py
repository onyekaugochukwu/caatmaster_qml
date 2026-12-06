"""SQL syntax highlighting for a QML TextEdit (via its QQuickTextDocument)."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat

KEYWORDS = ("SELECT FROM WHERE AND OR NOT IN IS NULL AS ON JOIN LEFT RIGHT INNER OUTER FULL GROUP BY "
            "ORDER HAVING LIMIT OFFSET UNION ALL DISTINCT CASE WHEN THEN ELSE END BETWEEN LIKE ILIKE "
            "WITH DESC ASC INTERVAL CAST TRUE FALSE").split()
FUNCTIONS = ("ABS COUNT SUM AVG MIN MAX ROUND UPPER LOWER TRIM LENGTH COALESCE DATE_TRUNC EXTRACT "
             "STRFTIME SPLIT_PART REGEXP_MATCHES CONCAT NOW CURRENT_DATE").split()


class SqlHighlighter(QSyntaxHighlighter):
    def __init__(self, document, colors: dict):
        super().__init__(document)
        self._kw = re.compile(r"\b(" + "|".join(KEYWORDS) + r")\b", re.IGNORECASE)
        self._fn = re.compile(r"\b(" + "|".join(FUNCTIONS) + r")\s*(?=\()", re.IGNORECASE)
        self._num = re.compile(r"(?<![\w.])\d[\d_]*(?:\.\d+)?\b")
        self._str = re.compile(r"'(?:[^']|'')*'")
        self._param = re.compile(r"\{\{\s*\w+\s*\}\}")
        self._comment = re.compile(r"--.*$")
        self.set_colors(colors)

    def set_colors(self, c: dict):
        def fmt(color, bold=False, italic=False, bg=None):
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.DemiBold)
            if italic:
                f.setFontItalic(True)
            if bg:
                f.setBackground(QColor(bg))
            return f
        self.f_kw = fmt(c["keyword"], bold=True)
        self.f_fn = fmt(c["function"])
        self.f_num = fmt(c["number"])
        self.f_str = fmt(c["string"])
        self.f_param = fmt(c["param"], bold=True, bg=c["paramBg"])
        self.f_comment = fmt(c["comment"], italic=True)
        self.rehighlight()

    def highlightBlock(self, text: str):
        for rx, f in ((self._kw, self.f_kw), (self._fn, self.f_fn), (self._num, self.f_num),
                      (self._str, self.f_str), (self._param, self.f_param), (self._comment, self.f_comment)):
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), f)
