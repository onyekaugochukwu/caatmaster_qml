# CaatMaster · QML prototype

A prototype of CaatMaster's desktop UI built with **Qt Quick (QML) + PySide6**, to judge whether
QML delivers a modern, SaaS-quality look before committing to a rewrite of the PySide Widgets UI.

It is wired to the real engine: the grid shows a Polars dataset through a Python model, the Split
column dialog previews and applies the engine's `split_columns_by_delimiter` operation as a
pipeline step, and the SQL screen runs DuckDB through `services.sql_query_service`.

## Run

```powershell
git clone --recurse-submodules https://github.com/onyekaugochukwu/caatmaster_qml
cd caatmaster_qml
pip install -r requirements.txt
python -m app.main                       # Fluent light
python -m app.main --theme studio_dark   # or fluent_dark, ledger
```

Switch themes live from the drop-down in the title bar. The rail opens **Data** (workspace),
**SQL** and **Components** (the design-system gallery); **Split column** opens the dialog.

Screenshots without a display: `python -m app.main --screen split --theme ledger --shot out.png`
(`--screen` is `workspace`, `split`, `sql` or `gallery`; `--demo-split` applies a split first).

## What's here

| Path | What |
|---|---|
| `qml/components/` | Design system: Btn, Field, SelectBox, CheckBox, Toggle, Segmented, Tabs, Chip, Kbd, Card, Shadow, Modal, Toast, ToolTipBubble, NavRail, TitleBar, DataGrid, CodeEditor, Histogram, ThinScrollBar, Icon |
| `qml/screens/` | Workspace, Split column dialog, SQL editor, component gallery |
| `app/theme.py` | Four themes (Fluent light/dark, Studio dark, Ledger) as one token set, exposed to QML as `theme.t` |
| `app/models.py` | `PolarsTableModel` (reads cells on demand, so large frames scroll smoothly), column profiles |
| `app/backend.py` | Bridge to the engine: dataset pipeline, split preview/apply, undo, SQL, parameters |
| `app/icons.py` | Theme-coloured SVG icons via `image://icon/<name>?color=` |
| `app/sql_highlighter.py` | `QSyntaxHighlighter` attached to the QML editor (keywords, functions, strings, numbers, `{{parameters}}`) |
| `vendor/caatmaster_pyside` | Engine source (git submodule) |

## Design notes

- **No GPU required.** Shadows are layered translucent shapes rather than shader effects, so the
  UI looks the same on Citrix/VDI machines that fall back to Qt's software renderer.
- **Frameless window** with its own title bar (drag to move, double-click to maximise, window buttons).
- **One process, no server.** The engine runs in-process.
