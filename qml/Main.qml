import QtQuick
import QtQuick.Window
import QtQuick.Dialogs
import "components"
import "screens"
import "dialogs"

Window {
    id: win
    width: initialSize.w; height: initialSize.h
    minimumWidth: 1100; minimumHeight: 700
    visible: true
    flags: Qt.Window | Qt.FramelessWindowHint
    color: theme.t.app
    title: backend.hasProject ? backend.projectName + (backend.dirty ? " •" : "") + " – CaatMaster" : "CaatMaster"

    property string screen: ["split", "operation", "palette", "ai", "aisettings", "report", "import", "materiality"].indexOf(initialScreen) >= 0 ? "workspace" : initialScreen
    property bool closing: false

    // ------------------------------------------------------------ commands
    function go(s) { win.screen = s }
    function openOperation(op, preset) {
        if (!backend.hasDataset) { toast.show("Import or open a dataset first", "info"); return }
        if (op === "split_columns_by_delimiter") { splitDialog.open(); return }
        if (op === "sql_query") { go("sql"); return }
        opDialog.openFor(op, preset || {})
    }
    function save(after) {
        if (!backend.hasProject) return
        if (backend.saveProject()) { if (after) after() } else { saveDialog.after = after || null; saveDialog.open() }
    }
    function confirmDiscard(next) {
        if (!backend.hasProject || !backend.dirty) { next(); return }
        unsaved.next = next; unsaved.open()
    }
    function run(kind, key) {
        if (kind === "op") openOperation(key, {})
        else if (kind === "dataset") { backend.selectDataset(key); go("workspace") }
        else if (kind === "screen") go(key)
        else if (kind === "theme") theme.setTheme(key)
        else if (key === "import") importer.start()
        else if (key === "save") save()
        else if (key === "saveAs") saveDialog.open()
        else if (key === "exportWorkflow") workflowDialog.open()
        else if (key === "open") confirmDiscard(function() { openDialog.open() })
        else if (key === "new") confirmDiscard(function() { newProject.open() })
        else if (key === "close") confirmDiscard(function() { backend.closeProject(); go("home") })
        else if (key === "undo") backend.undoStep()
        else if (key === "refreshAll") backend.refreshAll()
        else if (key === "updateStale") backend.updateStale()
        else if (key === "quit") win.close()
    }

    Shortcut { sequence: "Ctrl+K"; onActivated: palette.open() }
    Shortcut { sequence: "Ctrl+J"; onActivated: aiPanel.shown = !aiPanel.shown }
    Shortcut { sequence: "Ctrl+S"; onActivated: win.save() }
    Shortcut { sequence: "Ctrl+Shift+S"; onActivated: saveDialog.open() }
    Shortcut { sequence: "Ctrl+O"; onActivated: win.run("action", "open") }
    Shortcut { sequence: "Ctrl+N"; onActivated: win.run("action", "new") }
    Shortcut { sequence: "Ctrl+I"; onActivated: importer.start() }
    Shortcut { sequence: "Ctrl+Z"; enabled: win.screen === "workspace"; onActivated: backend.undoStep() }

    onClosing: function(close) {
        if (!win.closing && backend.hasProject && backend.dirty && !screenshotMode) {
            close.accepted = false
            unsaved.next = function() { win.closing = true; win.close() }
            unsaved.open()
        }
    }

    // ------------------------------------------------------------ chrome
    TitleBar {
        id: titleBar
        width: parent.width
        window: win
        crumbs: !backend.hasProject ? [] : win.screen === "home" ? [backend.clientName, backend.projectName].filter(function(s){ return s !== "" })
              : win.screen === "sql" ? [backend.projectName, "SQL"]
              : win.screen === "tests" ? [backend.projectName, "Tests"]
              : win.screen === "findings" ? [backend.projectName, "Findings"]
              : win.screen === "charts" ? [backend.projectName, "Charts"]
              : win.screen === "reports" ? [backend.projectName, "Report"]
              : win.screen === "settings" ? ["Settings"]
              : win.screen === "gallery" ? ["Design system", "Components"]
              : [backend.projectName, backend.datasetName].filter(function(s){ return s !== "" })
        onSearchRequested: palette.open()
        onSaveRequested: win.save()
        onMenuRequested: function(item) { appMenu.openBelow(item) }
    }
    MenuPopup {
        id: appMenu
        menuWidth: 250
        items: [
            { key: "new", label: "New project…", icon: "plus", hint: "Ctrl N" },
            { key: "open", label: "Open project…", icon: "folder-open", hint: "Ctrl O" },
            { key: "save", label: "Save", icon: "save", hint: "Ctrl S", disabled: !backend.hasProject },
            { key: "saveAs", label: "Save as…", icon: "save", hint: "Ctrl Shift S", disabled: !backend.hasProject },
            { key: "exportWorkflow", label: "Export workflow for automated runs…", icon: "download", disabled: !backend.hasProject },
            { separator: true },
            { key: "import", label: "Import data…", icon: "upload", hint: "Ctrl I" },
            { separator: true },
            { key: "close", label: "Close project", icon: "x", disabled: !backend.hasProject },
            { key: "quit", label: "Exit", icon: "log-out" }
        ]
        onTriggered: function(key) { win.run("action", key) }
    }

    NavRail {
        id: rail
        anchors.top: titleBar.bottom; anchors.bottom: parent.bottom
        current: aiPanel.shown ? "ai" : win.screen === "workspace" ? "data" : win.screen
        items: [
            { key: "home", label: "Home", icon: "home" },
            { key: "data", label: "Data", icon: "database" },
            { key: "lineage", label: "Lineage", icon: "lineage", badge: backend.staleCount ? String(backend.staleCount) : "" },
            { key: "sql", label: "SQL", icon: "code" },
            { key: "tests", label: "Tests", icon: "check" },
            { key: "findings", label: "Findings", icon: "flag", badge: backend.findings.length ? String(backend.findings.length) : "" },
            { key: "charts", label: "Charts", icon: "chart" },
            { key: "reports", label: "Reports", icon: "file" },
            { key: "ai", label: "AI assistant", icon: "sparkle" }
        ]
        bottomItems: [ { key: "gallery", label: "Components", icon: "sliders" }, { key: "settings", label: "Settings", icon: "settings" } ]
        onActivated: function(key) {
            if (key === "data") go("workspace")
            else if (key === "home" || key === "sql" || key === "gallery") go(key)
            else if (key === "ai") aiPanel.shown = !aiPanel.shown
            else go(key)
        }
    }

    Item {
        anchors.left: rail.right; anchors.right: parent.right; anchors.top: titleBar.bottom; anchors.bottom: parent.bottom
        HomeScreen {
            anchors.fill: parent; visible: win.screen === "home"
            onNewProject: win.run("action", "new")
            onOpenProject: win.run("action", "open")
            onImportData: importer.start()
            onOpenRecent: function(path) { win.confirmDiscard(function() { backend.openProject(path); if (backend.hasProject) go("workspace") }) }
            onContinueWork: go("workspace")
        }
        WorkspaceScreen {
            anchors.fill: parent; visible: win.screen === "workspace"
            onSplitRequested: splitDialog.open()
            onOperationRequested: function(op, preset) { win.openOperation(op, preset) }
            onImportRequested: importer.start()
            onSqlRequested: go("sql")
            onRenameRequested: function(id, name) {
                prompt.title = "Rename dataset"; prompt.message = ""; prompt.inputLabel = "Name"; prompt.inputText = name
                prompt.confirmText = "Rename"; prompt.danger = false
                prompt.onAcceptedFn = function(t) { backend.renameDataset(id, t) }; prompt.open() }
            onDeleteRequested: function(id, name) {
                prompt.title = "Delete " + name + "?"; prompt.inputLabel = ""
                prompt.message = "The dataset and its steps are removed from this project. Source files on disk are not touched."
                prompt.confirmText = "Delete"; prompt.danger = true
                prompt.onAcceptedFn = function() { backend.deleteDataset(id) }; prompt.open() }
        }
        SqlScreen { anchors.fill: parent; visible: win.screen === "sql" }
        LineageScreen { anchors.fill: parent; visible: win.screen === "lineage"
                        onOpenDataset: function(id) { backend.selectDataset(id); go("workspace") } }
        GalleryScreen { anchors.fill: parent; visible: win.screen === "gallery" }
        TestsScreen { anchors.fill: parent; visible: win.screen === "tests"
                      onRunTest: function(op) { win.openOperation(op, {}) }
                      onOpenReport: function(id, n) { backend.openStepReport(id, n) } }
        ChartsScreen { anchors.fill: parent; visible: win.screen === "charts" }
        ReportsScreen { anchors.fill: parent; visible: win.screen === "reports" }
        SettingsScreen { anchors.fill: parent; visible: win.screen === "settings"; onAiSettingsRequested: aiSettings.open() }
        FindingsScreen { anchors.fill: parent; visible: win.screen === "findings"
                         onOpenReport: function(id, n) { backend.openStepReport(id, n) } }
        AiPanel { id: aiPanel; height: parent.height; z: 20; onSettingsRequested: aiSettings.open() }
    }

    // ------------------------------------------------------------ dialogs
    Rectangle { anchors.fill: parent; color: theme.t.scrim; z: 50
                visible: splitDialog.visible || opDialog.visible || aiSettings.visible || reportDialog.visible || newProject.visible || prompt.visible || unsaved.visible || importer.confirming
                MouseArea { anchors.fill: parent } }

    SplitColumnDialog { id: splitDialog }
    OperationDialog { id: opDialog }
    MaterialityDialog { id: materialityDialog }
    NewProjectDialog { id: newProject; onClosed: if (backend.hasProject && win.screen === "home") go("workspace") }
    ImportDialog { id: importer; anchors.fill: parent }
    PromptDialog { id: prompt; property var onAcceptedFn: null; onAccepted: function(t) { if (onAcceptedFn) onAcceptedFn(t) } }
    Modal {
        id: unsaved
        property var next: null
        width: 480; height: 210
        title: "Save changes to " + backend.projectName + "?"
        subtitle: "Your changes will be lost if you don't save them."
        iconName: "save"
        footer: [
            Btn { text: "Don't save"; onClicked: { unsaved.close(); if (unsaved.next) unsaved.next() } },
            Btn { text: "Cancel"; onClicked: unsaved.close() },
            Btn { text: "Save"; kind: "primary"; onClicked: { unsaved.close(); win.save(unsaved.next) } }
        ]
    }
    AiSettingsDialog { id: aiSettings }
    ReportDialog { id: reportDialog }
    Connections { target: backend; function onReportRequested(n) { reportDialog.report = backend.stepReport(n); reportDialog.open() } }
    Connections { target: backend
        function onAiOpenOperation(op, params, mid) { opDialog.aiMessageId = mid; win.openOperation(op, params) } }
    CommandPalette { id: palette; onCommand: function(kind, key) { win.run(kind, key) } }

    FileDialog {
        id: openDialog
        title: "Open project"
        nameFilters: ["CaatMaster projects (*.caat)", "Exported projects (*.zip *.json)", "All files (*)"]
        onAccepted: { backend.openProject(String(selectedFile)); if (backend.hasProject) go("workspace") }
    }
    FileDialog {
        id: saveDialog
        property var after: null
        title: "Save project as"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "caat"
        nameFilters: ["CaatMaster projects (*.caat)"]
        onAccepted: { backend.saveProjectAs(String(selectedFile)); if (after && !backend.dirty) after(); after = null }
    }

    FileDialog {
        id: workflowDialog
        title: "Export workflow (.caatflow)"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "caatflow"
        nameFilters: ["CaatMaster workflows (*.caatflow)"]
        onAccepted: backend.exportWorkflow(String(selectedFile))
    }

    SignInScreen { anchors.fill: parent; z: 90; visible: backend.signInRequired && !screenshotMode }
    Toast { id: toast; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 28; z: 100 }
    Connections { target: backend; function onToast(msg, kind) { toast.show(msg, kind) } }

    Component.onCompleted: {
        if (initialScreen === "split") splitDialog.open()
        else if (initialScreen === "operation") openOperation(initialOp || "filter_advanced", initialPreset)
        else if (initialScreen === "ai") aiPanel.shown = true
        else if (initialScreen === "aisettings") aiSettings.open()
        else if (initialScreen === "materiality") materialityDialog.open()
        else if (initialScreen === "import" && initialFile) importer.startWith(initialFile)
        else if (initialScreen === "report") backend.openStepReport(backend.datasetId, backend.stepCount)
    }
    Timer { running: screenshotMode && initialScreen === "palette"; interval: 300; onTriggered: palette.open() }
}
