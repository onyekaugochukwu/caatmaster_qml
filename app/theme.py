"""Design tokens for the QML UI, exposed to QML as ``theme`` (theme.t.<token>).

Four themes share one set of token names, so every component works in all
of them. Switching theme is live: QML bindings re-evaluate.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Property, Signal, Slot

_BASE_LIGHT = {
    "dark": False,
    "app": "#f6f7f9", "chrome": "#ffffff", "surface": "#ffffff", "surface2": "#fafafb",
    "hover": "#f2f3f5", "pressed": "#e9ebee", "selected": "#f1f1fd", "selectedStrong": "#e4e4fb",
    "border": "#e5e7eb", "borderStrong": "#d1d5db", "rowLine": "#f0f1f3",
    "text": "#0f1115", "text2": "#59616e", "text3": "#6b7280", "disabled": "#a1a7b0",
    "accent": "#5b5bd6", "accentHover": "#4b4bc4", "accentPressed": "#3f3fb0", "onAccent": "#ffffff",
    "accentSoft": "#eeeefc", "accentText": "#3f3fb0",
    "success": "#16a34a", "successText": "#15803d", "successSoft": "#e7f6ec",
    "warning": "#d97706", "warningText": "#92400e", "warningSoft": "#fef3c7",
    "danger": "#dc2626", "dangerText": "#b91c1c", "dangerSoft": "#fdecec",
    "scrim": "#520f1115", "shadow": "#0f1115",
    "keyword": "#7c3aed", "function": "#0e7490", "string": "#b45309", "number": "#b45309",
    "comment": "#6b7280", "param": "#3f3fb0", "paramBg": "#eeeefc", "gutter": "#9ca3af", "currentLine": "#f7f7fe",
    "radiusSm": 6, "radiusMd": 8, "radiusLg": 12,
    "fontUi": "Inter", "fontDisplay": "Inter", "fontMono": "JetBrains Mono",
    "shadowStrength": 1.0,
}

THEMES = {
    "fluent_light": dict(_BASE_LIGHT, label="Fluent light"),
    "fluent_dark": dict(_BASE_LIGHT, label="Fluent dark", dark=True,
        app="#0d0f12", chrome="#15181c", surface="#15181c", surface2="#1a1d22", hover="#1f2329",
        pressed="#262a31", selected="#22234a", selectedStrong="#2b2d5c", border="#262a31",
        borderStrong="#353b44", rowLine="#1e2126", text="#e8eaed", text2="#a1a9b4", text3="#8e96a2",
        disabled="#5b636e", accent="#8b8cf7", accentHover="#a0a1fa", accentPressed="#7071e0",
        onAccent="#0d0f12", accentSoft="#25264c", accentText="#c3c4ff", success="#4ade80",
        successText="#6ee7a0", successSoft="#14301f", warning="#f5b544", warningText="#fbd38d",
        warningSoft="#3a2a10", danger="#f87171", dangerText="#fca5a5", dangerSoft="#3a1717",
        scrim="#99000000", shadow="#000000", keyword="#c4b5fd", function="#67e8f9", string="#fcd34d",
        number="#fcd34d", comment="#7b8494", param="#c3c4ff", paramBg="#25264c", gutter="#4b5361",
        currentLine="#1b1e24", shadowStrength=2.0),
    "studio_dark": dict(_BASE_LIGHT, label="Studio dark", dark=True,
        app="#0b0d10", chrome="#101318", surface="#0e1115", surface2="#101318", hover="#171b21",
        pressed="#1e232b", selected="#12302d", selectedStrong="#17403b", border="#1f242c",
        borderStrong="#2b323c", rowLine="#151920", text="#d7dae0", text2="#9aa3af", text3="#8b93a1",
        disabled="#4b5361", accent="#2dd4bf", accentHover="#5eead4", accentPressed="#14b8a6",
        onAccent="#04201c", accentSoft="#12302d", accentText="#5eead4", success="#4ade80",
        successText="#6ee7a0", successSoft="#14301f", warning="#fbbf24", warningText="#fcd34d",
        warningSoft="#2a2210", danger="#f87171", dangerText="#fca5a5", dangerSoft="#3a1717",
        scrim="#a6000000", shadow="#000000", keyword="#f472b6", function="#67e8f9", string="#a3e635",
        number="#fbbf24", comment="#6b7484", param="#5eead4", paramBg="#123b37", gutter="#4b5361",
        currentLine="#151a21", radiusSm=4, radiusMd=5, radiusLg=8, shadowStrength=2.0),
    "ledger": dict(_BASE_LIGHT, label="Ledger",
        app="#fbf8f3", chrome="#f6f1e8", surface="#ffffff", surface2="#fcfaf6", hover="#f4eee3",
        pressed="#ece4d5", selected="#eef5f1", selectedStrong="#dcebe2", border="#e4dccd",
        borderStrong="#d3c8b4", rowLine="#f3ede3", text="#1c1a17", text2="#5f594f", text3="#6a6459",
        disabled="#a39b8d", accent="#1f6f54", accentHover="#185a44", accentPressed="#134636",
        onAccent="#ffffff", accentSoft="#e6f0ea", accentText="#1f6f54", success="#2f7d32",
        successText="#2f7d32", successSoft="#e8f3e8", warning="#b7791f", warningText="#8a5a12",
        warningSoft="#fbf1df", danger="#a63a24", dangerText="#a63a24", dangerSoft="#f8e4de",
        scrim="#4d1c1a17", shadow="#1c1a17", keyword="#1f6f54", function="#8a5a12", string="#8a5a12",
        number="#8a5a12", comment="#8c8577", param="#1f6f54", paramBg="#e5f0ea", gutter="#b3aa99",
        currentLine="#fbf6ec", fontDisplay="Source Serif 4"),
}


class ThemeBridge(QObject):
    changed = Signal()

    def __init__(self, name: str = "fluent_light", parent=None):
        super().__init__(parent)
        self._name = name if name in THEMES else "fluent_light"

    @Property("QVariantMap", notify=changed)
    def t(self):
        return THEMES[self._name]

    @Property(str, notify=changed)
    def name(self):
        return self._name

    @Property("QVariantList", constant=True)
    def names(self):
        return [{"key": k, "label": v["label"]} for k, v in THEMES.items()]

    @Slot(str)
    def setTheme(self, name: str):
        if name in THEMES and name != self._name:
            self._name = name
            self.changed.emit()

    @Slot(str, result="QVariantMap")
    def preview(self, name: str):
        return THEMES.get(name, THEMES[self._name])

    def colors(self) -> dict:
        return THEMES[self._name]
