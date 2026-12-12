# CaatMaster (QML)

CaatMaster's desktop app rebuilt with **Qt Quick (QML) + PySide6** on the existing engine.
Build in progress: see *Status* below.

It is wired to the real engine: the grid shows a Polars dataset through a Python model, the Split
column dialog previews and applies the engine's `split_columns_by_delimiter` operation as a
pipeline step, and the SQL screen runs DuckDB through `services.sql_query_service`.

## Install (Windows)

Download `CaatMaster-Setup-*.exe` from the latest successful **build** run (Actions → build → artifacts) and run it. It installs for the current user only (no administrator rights), adds Start menu and desktop shortcuts, opens `.caat` files, and uninstalls cleanly from *Settings → Apps*.

### Publishing a release

On GitHub: **Releases › Draft a new release**, type a new tag such as `v1.0.0`,
**Publish release**. The build starts automatically and attaches
`CaatMaster-Setup-<version>.exe` to that release about 15 minutes later.
Every push to `main` also builds the installer; it is on the Actions run page
under *Artifacts*.

## Run from source

```powershell
git clone https://github.com/onyekaugochukwu/caatmaster_qml
cd caatmaster_qml
pip install -r requirements.txt
python -m app.main                       # opens on Home (resumes the last project)
python -m app.main --theme studio_dark   # or fluent_dark, ledger
```

Switch themes live from the drop-down in the title bar. The rail opens **Data** (workspace),
**SQL** and **Components** (the design-system gallery); **Split column** opens the dialog.

Build the installer yourself: `pip install pyinstaller`, `pyinstaller caatmaster_qml.spec --noconfirm`, then `iscc installer\CaatMaster.iss` (Inno Setup 6).

Screenshots without a display: `python -m app.main --screen split --theme ledger --shot out.png`
(`--screen` is `home`, `workspace`, `split`, `sql`, `gallery`, `operation --op <id>` or `palette`; `--sample` opens the sample project, `--open x.caat` a saved one).

## Status

| Stage | Scope | State |
|---|---|---|
| 1 | Projects (.caat open/save, recent, unsaved-changes guard), import CSV/Excel/JSON/Parquet/text, dataset tree, Home | done |
| 2 | Every registry operation through one schema-driven dialog with live preview; step enable/move/delete; command palette (Ctrl K); column menu; SQL over all datasets with editable parameters; export | done |
| 3 | AI assistant drawer (Ctrl J): answers from real data, read-only SQL, charts, proposed steps/datasets that need approval; provider settings; AI operations preview on 10 rows | done |
| 4 | Tests library; engine analysis reports (Benford chart, MAD verdict, tables) in the live preview and per step; IFRS 9/15/16, IAS 2/12/21/36/37, SOX, COSO wizards (column-role mapping, thresholds, conflict tables with templates); Findings across datasets | done |
| 5 | Charts (14 engine chart types, rendered in the app theme, pin to report); engagement report (PDF, web page, Excel workbook) from overview, parameters, datasets, audit trail, test reports, findings and charts; Settings (themes, AI providers and activity log, ML models, sign-in, about); optional sign-in | done |
| 6 | Windows: PyInstaller folder build, one-click per-user installer (no admin; Start menu, desktop, .caat association; clean uninstall), CI that runs the smoke tests, renders every screen and launches the packaged app | done |

Tests: `python -m pytest engine/tests` (engine), `python tests/smoke_ops.py` (previews every operation), `python tests/smoke_flow.py` (import → steps → join → SQL → save → reopen) , `python tests/smoke_wizards.py` (IFRS/IAS/SOX/COSO) and `python tests/smoke_reports.py` (charts and report exports).

## Running without anyone at the keyboard

Workflows run headless with the `caatmaster` command (installed with the app,
or `pip install` the engine, or the Docker image), from Task Scheduler,
Airflow, Dagster or Kestra. Exit code 0 clean, 1 findings, 2 failed; every run
writes `run.json`. See [examples/README.md](examples/README.md).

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
| `engine/` | The `caatmaster` engine package (Qt-free): import, steps, tests, reports, `.caat` format. Its own tests: `pytest engine/tests` |

## Design notes

- **No GPU required.** Shadows are layered translucent shapes rather than shader effects, so the
  UI looks the same on Citrix/VDI machines that fall back to Qt's software renderer.
- **Frameless window** with its own title bar (drag to move, double-click to maximise, window buttons).
- **One process, no server.** The engine runs in-process.
