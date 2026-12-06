"""Icon provider: ``image://icon/<name>?color=<hex>`` renders a bundled
stroke SVG (Lucide-style, 24x24) in any colour, so icons follow the theme.
Works with Qt Quick's software renderer (no shaders)."""
from __future__ import annotations

from urllib.parse import parse_qs

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtSvg import QSvgRenderer

# Path data only; stroke styling is applied below.
PATHS = {
    "home": "M3 11l9-7 9 7v9h-6v-6H9v6H3z",
    "database": "M4 6c0-2 16-2 16 0v12c0 2-16 2-16 0zM4 6c0 2 16 2 16 0M4 12c0 2 16 2 16 0",
    "table": "M4 5h16v14H4zM4 10h16M10 5v14",
    "code": "M8 6l-5 6 5 6M16 6l5 6-5 6",
    "chart": "M4 20V6M9 20v-9M14 20v-6M19 20v-4",
    "flag": "M5 21V4h11l-2 4 2 4H5",
    "file": "M6 3h12v18H6zM9 8h6M9 12h6M9 16h3",
    "sparkle": "M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z",
    "settings": "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
    "search": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14M20 20l-4-4",
    "play": "M7 5l12 7-12 7z",
    "plus": "M12 5v14M5 12h14",
    "x": "M6 6l12 12M18 6L6 18",
    "chevron-down": "M6 9l6 6 6-6",
    "chevron-right": "M9 6l6 6-6 6",
    "check": "M5 12.5l4.5 4.5L19 7.5",
    "refresh": "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
    "split": "M12 4v16M5 8l-3 4 3 4M19 8l3 4-3 4",
    "columns": "M5 4v16M12 4v16M19 4v16",
    "rows": "M4 5h16M4 12h16M4 19h16",
    "text": "M5 6h14M12 6v13",
    "calendar": "M4 6h16v14H4zM4 10h16M9 3v4M15 3v4",
    "hash": "M5 9h14M5 15h14M10 4L8 20M16 4l-2 16",
    "undo": "M9 14L4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
    "derived": "M6 4v10a4 4 0 0 0 4 4h8M15 15l3 3-3 3",
    "moon": "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z",
    "sun": "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10M12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
    "filter": "M4 5h16l-6 8v6l-4-2v-4z",
    "save": "M5 4h11l3 3v13H5zM8 4v5h7M8 20v-6h8v6",
    "download": "M12 4v11M7 10l5 5 5-5M5 20h14",
    "folder": "M3 7h6l2 2h10v10H3z",
    "history": "M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 8v4l3 2",
    "minus": "M5 12h14",
    "square": "M5 5h14v14H5z",
    "sliders": "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6",
    "more": "M5 12h.01M12 12h.01M19 12h.01",
    "info": "M12 16v-4M12 8h.01M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18",
    "alert": "M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
}


class IconProvider(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.Image)

    def requestImage(self, id_: str, size: QSize, requested: QSize) -> QImage:
        name, _, query = id_.partition("?")
        params = parse_qs(query)
        color = params.get("color", ["#5b6472"])[0]
        stroke = params.get("w", ["1.8"])[0]
        filled = name == "play"
        path = PATHS.get(name, PATHS["square"])
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
               f'fill="{color if filled else "none"}" stroke="{color}" stroke-width="{stroke}" '
               f'stroke-linecap="round" stroke-linejoin="round"><path d="{path}"/></svg>')
        w = requested.width() if requested.width() > 0 else 48
        h = requested.height() if requested.height() > 0 else 48
        image = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        QSvgRenderer(QByteArray(svg.encode())).render(painter)
        painter.end()
        if size is not None:
            size.setWidth(w)
            size.setHeight(h)
        return image
