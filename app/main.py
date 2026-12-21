"""CaatMaster QML prototype.

    python -m app.main                         # run the app
    python -m app.main --theme studio_dark     # start in a theme
    python -m app.main --screen sql --shot out.png   # render one screen to PNG and exit
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Source checkout: the repo root. Frozen (PyInstaller): the bundle folder.
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def _add_engine_to_path():
    # Source checkout: the engine package lives in engine/src. Frozen builds
    # and pip installs already have it importable.
    src = ROOT / "engine" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))


def main(argv=None) -> int:
    os.environ.setdefault("MPLBACKEND", "Agg")   # charts are rendered to PNG, often off the GUI thread
    parser = argparse.ArgumentParser()
    parser.add_argument("--theme", default="fluent_light")
    parser.add_argument("--screen", default="home", choices=["home", "workspace", "split", "sql", "gallery", "operation", "palette", "ai", "aisettings", "tests", "findings", "report", "charts", "reports", "settings", "import", "lineage", "materiality"])
    parser.add_argument("--shot", help="Render to this PNG and exit")
    parser.add_argument("--size", default="1440x900")
    parser.add_argument("--software", action="store_true", help="Force the software renderer")
    parser.add_argument("--sample", action="store_true", help="Open the sample project")
    parser.add_argument("--open", help="Open this .caat project")
    parser.add_argument("--op", default="", help="Operation id for --screen operation")
    parser.add_argument("--preset", default="", help="JSON settings to open --op with (for screenshots)")
    parser.add_argument("--dataset", default="", help="Dataset to make active after --open (for screenshots)")
    parser.add_argument("--file", default="", help="File to check for --screen import")
    parser.add_argument("--demo-tests", action="store_true", help="Run a few tests first (for screenshots)")
    parser.add_argument("--demo-ai", action="store_true", help="Scripted AI conversation (for screenshots)")
    parser.add_argument("--demo-split", action="store_true", help="Apply a split step first (for screenshots)")
    args = parser.parse_args(argv)

    _add_engine_to_path()
    from caatmaster.core import app_settings
    app_settings.use_json_backend()

    from PySide6.QtCore import QUrl, QTimer
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
    from PySide6.QtQuickControls2 import QQuickStyle

    if args.shot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if args.software or args.shot:
        QQuickWindow.setGraphicsApi(QSGRendererInterface.Software)
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication(sys.argv)
    app.setApplicationName("CaatMaster")
    app.setOrganizationName("CaatMaster")
    from PySide6.QtGui import QIcon
    icon = ROOT / "assets" / "caatmaster.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    for f in (ROOT / "assets" / "fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(f))

    from .backend import Backend
    from .icons import IconProvider
    from .theme import ThemeBridge

    from caatmaster.core import app_settings as _s
    theme = ThemeBridge(args.theme if (args.shot or args.theme != "fluent_light") else (_s.get("ui/theme", "") or args.theme))
    backend = Backend(theme.colors)
    theme.changed.connect(backend.refreshHighlighters)
    if args.open:
        backend.openProject(args.open)
        if args.dataset and backend.project:
            hit = next((d.id for d in backend.project.list_datasets() if d.name == args.dataset), None)
            if hit:
                backend.selectDataset(hit)
        if args.screen == "home":
            args.screen = "workspace"
    elif not args.shot and not args.sample and args.screen == "home":
        # resume the project that was open last time (as the desktop app does)
        from caatmaster.core.session_state import get_active_project
        last = get_active_project()
        if last and Path(last).exists():
            backend.openProject(last)
    elif args.sample or args.screen not in ("home", "palette", "aisettings"):
        backend.openSampleProject()
    if args.demo_tests:
        backend.applyOperation("audit_duplicate_detection", {"columns": ["Account", "Amount"]}, False, "")
        backend.applyOperation("audit_round_numbers", {"column": "Amount", "threshold": 0.9}, False, "")
        backend.applyOperation("audit_outlier_detection", {"column": "Amount", "method": "iqr"}, False, "")
        backend.applyOperation("audit_benford_law", {"column": "Amount"}, False, "")
    if args.demo_split:
        backend.applySplit("Description", "Custom", " – ", 1, "desc_item", "desc_site")

    if args.demo_ai:
        from .demo_ai import install
        install(backend.ai_manager)
        backend.aiChanged.emit()
        queue = ["How many self-approved journals are there?", "Filter to journals just under the 5m limit",
                 "chart totals by account", "make a dataset of the near-limit consulting journals"]

        def pump():
            if queue and not backend.aiBusy:
                backend.sendAi(queue.pop(0))
            if queue:
                QTimer.singleShot(120, pump)
        QTimer.singleShot(200, pump)

    engine = QQmlApplicationEngine()
    engine.addImageProvider("icon", IconProvider())
    ctx = engine.rootContext()
    ctx.setContextProperty("theme", theme)
    ctx.setContextProperty("backend", backend)
    ctx.setContextProperty("gridModel", backend.grid)
    ctx.setContextProperty("profileModel", backend.profiles)
    ctx.setContextProperty("stepsModel", backend.steps)
    ctx.setContextProperty("datasetsModel", backend.datasets)
    ctx.setContextProperty("previewModel", backend.preview)
    ctx.setContextProperty("opPreviewModel", backend.opPreview)
    ctx.setContextProperty("sqlModel", backend.sqlResult)
    ctx.setContextProperty("importPreviewModel", backend.importPreview)
    ctx.setContextProperty("sqlProfileModel", backend.sqlProfiles)
    ctx.setContextProperty("chatModel", backend.chat)
    ctx.setContextProperty("findingModel", backend.findingGrid)
    w, h = (int(x) for x in args.size.split("x"))
    ctx.setContextProperty("initialScreen", args.screen)
    ctx.setContextProperty("initialOp", args.op)
    import json as _json
    ctx.setContextProperty("initialPreset", _json.loads(args.preset) if args.preset else {})
    ctx.setContextProperty("initialFile", os.path.abspath(args.file) if args.file else "")
    ctx.setContextProperty("initialSize", {"w": w, "h": h})
    ctx.setContextProperty("screenshotMode", bool(args.shot))

    engine.load(QUrl.fromLocalFile(str(ROOT / "qml" / "Main.qml")))
    if not engine.rootObjects():
        return 1
    window = engine.rootObjects()[0]

    if args.shot:
        def grab():
            image = window.grabWindow()
            ok = image.save(args.shot)
            print(f"saved {args.shot}: {ok} {image.width()}x{image.height()}", flush=True)
            os._exit(0)   # skip teardown: screenshots only
        QTimer.singleShot(2500, grab)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
