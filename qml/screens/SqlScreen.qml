import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import "../components"
import "../dialogs"

// SQL editor over the engine's DuckDB service. Every dataset in the
// project is a table; {{parameters}} come from the project.
Item {
    id: root
    property var tabs: []
    property int current: 0
    property var expanded: ({})
    property int tabCounter: 1

    function defaultQuery() {
        var t = backend.datasetSqlName
        if (!t) return "-- Import a dataset to query it here\n"
        var cols = backend.columnNames
        if (cols.indexOf("Posted_By") >= 0 && cols.indexOf("Approved_By") >= 0 && cols.indexOf("Amount") >= 0 && backend.parameters.some(function(p){ return p.k === "sod_threshold" }))
            return "-- Self-approved journals at or above the SoD threshold\nSELECT JE_ID, Posting_Date, Account, Amount,\n       Posted_By, Approved_By\nFROM   " + t + "\nWHERE  Posted_By = Approved_By\n  AND  ABS(Amount) >= {{sod_threshold}}\nORDER  BY Amount DESC;"
        return "SELECT *\nFROM   " + t + "\nLIMIT  100;"
    }
    function newTab(text) {
        var a = tabs.slice(); a.push({ title: "Query " + tabCounter, text: text || defaultQuery() }); tabCounter++
        syncEditor(); tabs = a; current = a.length - 1; editor.text = a[current].text
    }
    function syncEditor() { if (tabs.length && current < tabs.length) { var a = tabs; a[current].text = editor.text } }
    function selectTab(i) { syncEditor(); current = i; editor.text = tabs[i].text }
    function closeTab(i) {
        if (tabs.length === 1) { editor.text = defaultQuery(); return }
        syncEditor(); var a = tabs.slice(); a.splice(i, 1); tabs = a; current = Math.min(current, a.length - 1); editor.text = a[current].text
    }
    function run() { syncEditor(); backend.runSql(editor.text) }
    Component.onCompleted: { tabs = [{ title: "Query 1", text: defaultQuery() }]; tabCounter = 2; editor.text = tabs[0].text; if (backend.hasDataset) run() }
    Connections { target: backend; function onProjectChanged() { root.tabs = [{ title: "Query 1", text: root.defaultQuery() }]; root.current = 0; root.tabCounter = 2; editor.text = root.tabs[0].text } }

    PromptDialog { id: prompt; property var fn: null; onAccepted: function(t) { if (fn) fn(t) } }
    FileDialog { id: exportDialog; title: "Export results"; fileMode: FileDialog.SaveFile; defaultSuffix: "csv"
                 nameFilters: ["CSV (*.csv)", "Excel workbook (*.xlsx)", "Parquet (*.parquet)", "JSON (*.json)"]
                 onAccepted: backend.exportData("sql", String(selectedFile)) }

    // ------------------------------------------------------------ schema
    Rectangle {
        id: schema
        width: 272; height: parent.height
        color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 12; anchors.topMargin: 16
            spacing: 8
            RowLayout { Layout.fillWidth: true; Layout.leftMargin: 4
                Text { text: "Tables"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                Text { text: "double-click to insert"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 } }
            Flickable {
                Layout.fillWidth: true; Layout.fillHeight: true
                contentHeight: tablesCol.implicitHeight; clip: true; boundsBehavior: Flickable.StopAtBounds
                Column {
                    id: tablesCol; width: parent.width; spacing: 2
                    Repeater {
                        model: backend.schemaTables
                        Column {
                            id: tbl
                            required property var modelData
                            readonly property bool open: root.expanded[modelData.name] !== undefined ? root.expanded[modelData.name] : modelData.active
                            width: tablesCol.width
                            Rectangle {
                                width: parent.width; height: 34; radius: theme.t.radiusMd
                                color: tbl.modelData.active ? theme.t.accentSoft : tma.containsMouse ? theme.t.hover : "transparent"
                                Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 7; width: parent.width - 60
                                    Icon { name: tbl.open ? "chevron-down" : "chevron-right"; size: 13; stroke: 2.2; anchors.verticalCenter: parent.verticalCenter
                                           color: tbl.modelData.active ? theme.t.accentText : theme.t.text3 }
                                    Icon { name: "table"; size: 15; anchors.verticalCenter: parent.verticalCenter; color: tbl.modelData.active ? theme.t.accentText : theme.t.text3 }
                                    Text { text: tbl.modelData.name; font.family: theme.t.fontMono; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter
                                           color: tbl.modelData.active ? theme.t.accentText : theme.t.text; font.weight: tbl.modelData.active ? Font.DemiBold : Font.Normal
                                           elide: Text.ElideRight; width: parent.width - 40 } }
                                Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                                       text: tbl.modelData.rows; color: tbl.modelData.active ? theme.t.accentText : theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                                MouseArea { id: tma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: { var e = root.expanded; e[tbl.modelData.name] = !tbl.open; root.expanded = e }
                                    onDoubleClicked: editor.insertText(tbl.modelData.name) }
                            }
                            Repeater {
                                model: tbl.open ? tbl.modelData.columns : []
                                Rectangle {
                                    required property var modelData
                                    width: tablesCol.width; height: 27; radius: theme.t.radiusSm
                                    color: cma.containsMouse ? theme.t.hover : "transparent"
                                    Text { x: 44; anchors.verticalCenter: parent.verticalCenter; text: modelData.name; color: theme.t.text
                                           font.family: theme.t.fontMono; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width - 130 }
                                    Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                                           text: modelData.type; color: theme.t.text3; font.family: theme.t.fontMono; font.pixelSize: 11 }
                                    MouseArea { id: cma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                onDoubleClicked: editor.insertText(/^[A-Za-z_][A-Za-z0-9_]*$/.test(modelData.name) ? modelData.name : "\"" + modelData.name + "\"") }
                                }
                            }
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
            RowLayout { Layout.fillWidth: true; Layout.leftMargin: 4
                Text { text: "Parameters"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                Btn { kind: "ghost"; compact: true; iconName: "hash"; text: "Materiality"; enabled: backend.hasProject
                      onClicked: materialityDialog.open() }
                Btn { kind: "ghost"; compact: true; iconName: "plus"; implicitWidth: 26; enabled: backend.hasProject
                      onClicked: { prompt.title = "New parameter"; prompt.message = "Reference it in SQL and steps as {{name}}. Enter name=value, e.g. materiality=25000000"
                                   prompt.inputLabel = "Parameter"; prompt.inputText = ""; prompt.confirmText = "Add"; prompt.danger = false
                                   prompt.fn = function(t) { var i = t.indexOf("="); if (i > 0) { var v = t.substring(i + 1).trim(); var n = Number(v.replace(/,/g, ""))
                                       backend.setParameter(t.substring(0, i).trim(), v !== "" && !isNaN(n) ? n : v) } }
                                   prompt.open() } } }
            Text { visible: backend.parameters.length === 0; Layout.leftMargin: 4; text: "None yet"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Repeater {
                model: backend.parameters
                Rectangle {
                    required property var modelData
                    Layout.fillWidth: true; implicitHeight: 32; radius: theme.t.radiusMd; color: pma.containsMouse ? theme.t.hover : theme.t.surface; border.color: theme.t.border
                    Text { x: 10; anchors.verticalCenter: parent.verticalCenter; text: "{{" + modelData.k + "}}"; color: theme.t.param
                           font.family: theme.t.fontMono; font.pixelSize: 11; elide: Text.ElideRight; width: parent.width - pv.width - 30 }
                    Text { id: pv; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           width: Math.min(implicitWidth, parent.width * 0.45); elide: Text.ElideRight
                           text: modelData.v; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold; font.features: { "tnum": 1 } }
                    MouseArea { id: pma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: { var k = modelData.k
                            prompt.title = "Edit {{" + k + "}}"; prompt.message = "Every query and step that uses it picks up the new value. Leave empty to remove it."
                            prompt.inputLabel = "Value"; prompt.inputText = String(modelData.raw); prompt.confirmText = "Save"; prompt.danger = false
                            prompt.fn = function(t) { if (t.trim() === "") backend.removeParameter(k); else { var n = Number(t.replace(/,/g, "")); backend.setParameter(k, isNaN(n) ? t : n) } }
                            prompt.open() }
                        onDoubleClicked: editor.insertText("{{" + modelData.k + "}}") }
                }
            }
        }
    }

    // ------------------------------------------------------------ editor + results
    ColumnLayout {
        anchors.left: schema.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.margins: 18; anchors.topMargin: 12
        spacing: 12

        RowLayout {   // query tabs
            Layout.fillWidth: true; spacing: 4
            Repeater {
                model: root.tabs
                Rectangle {
                    required property var modelData
                    required property int index
                    readonly property bool on: index === root.current
                    implicitWidth: qt.implicitWidth + (on ? 52 : 24); implicitHeight: 32; radius: theme.t.radiusMd
                    color: on ? theme.t.surface : qtm.containsMouse ? theme.t.hover : "transparent"
                    border.color: on ? theme.t.border : "transparent"
                    Row { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                        Rectangle { visible: on; width: 6; height: 6; radius: 3; color: theme.t.accent; anchors.verticalCenter: parent.verticalCenter }
                        Text { id: qt; text: modelData.title; color: on ? theme.t.text : theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12
                               font.weight: on ? Font.DemiBold : Font.Medium } }
                    MouseArea { id: qtm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.selectTab(index) }
                    Icon { visible: on; name: "x"; size: 11; color: theme.t.text3; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           MouseArea { anchors.fill: parent; anchors.margins: -5; cursorShape: Qt.PointingHandCursor; onClicked: root.closeTab(index) } }
                }
            }
            Btn { kind: "ghost"; iconName: "plus"; compact: true; implicitWidth: 28; onClicked: root.newTab("") }
            Item { Layout.fillWidth: true }
            Text { visible: backend.hasDataset; text: "Active dataset "; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Text { text: backend.datasetSqlName; color: theme.t.text; font.family: theme.t.fontMono; font.pixelSize: 12; font.weight: Font.DemiBold }
            Chip { text: "DuckDB"; tone: "outline" }
        }

        Card {   // editor
            Layout.fillWidth: true; Layout.preferredHeight: 290; padding: 0
            Item {
                anchors.fill: parent
                Row {
                    x: 12; y: 10; spacing: 8
                    Btn { text: "Run"; kind: "primary"; iconName: "play"; shortcutText: "Ctrl ↵"; enabled: backend.hasProject; onClicked: root.run() }
                    Btn { text: "Clear"; kind: "ghost"; onClicked: editor.text = "" }
                }
                Text { anchors.right: parent.right; anchors.rightMargin: 16; y: 19; text: "Tables: every dataset in the project · parameters: {{name}}"
                       color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                CodeEditor {
                    id: editor
                    x: 12; y: 54; width: parent.width - 24; height: parent.height - 66
                    Shortcut { sequences: ["Ctrl+Return", "Ctrl+Enter"]; enabled: root.visible; onActivated: root.run() }
                }
            }
        }

        Card {   // results
            Layout.fillWidth: true; Layout.fillHeight: true; padding: 0
            ColumnLayout {
                anchors.fill: parent; spacing: 0
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 14; Layout.rightMargin: 14; Layout.topMargin: 2
                    Tabs { Layout.preferredWidth: 200; model: ["Results  " + backend.sqlRowCount.toLocaleString(Qt.locale("en_US"), "f", 0)] }
                    Item { Layout.fillWidth: true }
                    Text { text: backend.sqlInfo; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                }
                Rectangle {
                    visible: backend.sqlError !== ""
                    Layout.fillWidth: true; Layout.margins: 14; implicitHeight: errT.implicitHeight + 24; radius: theme.t.radiusMd; color: theme.t.dangerSoft
                    Icon { x: 12; y: 13; name: "alert"; size: 15; color: theme.t.dangerText }
                    Text { id: errT; x: 36; y: 12; width: parent.width - 48; wrapMode: Text.Wrap; text: backend.sqlError; color: theme.t.dangerText
                           font.family: theme.t.fontMono; font.pixelSize: 12; maximumLineCount: 6; elide: Text.ElideRight }
                }
                DataGrid {
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 12; Layout.topMargin: 8
                    model: sqlModel; profiles: backend.sqlColumnProfiles; showProfiles: false
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
                RowLayout {
                    Layout.fillWidth: true; Layout.margins: 12; spacing: 8
                    Text { text: "Use these results"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                    Btn { text: "Create dataset"; kind: "primary"; iconName: "plus"; enabled: backend.sqlRowCount > 0 || backend.sqlInfo !== ""
                          onClicked: { prompt.title = "Create dataset from query"; prompt.message = ""; prompt.inputLabel = "Dataset name"
                                       prompt.inputText = root.tabs[root.current].title.replace(/\s+/g, "_"); prompt.confirmText = "Create"; prompt.danger = false
                                       prompt.fn = function(t) { root.syncEditor(); backend.sqlResultToDataset(editor.text, t) }; prompt.open() } }
                    Btn { text: "Add as step to " + backend.datasetName; iconName: "layers"; enabled: backend.hasDataset
                          onClicked: { root.syncEditor(); backend.sqlAsStep(editor.text) } }
                    Item { Layout.fillWidth: true }
                    Btn { text: "Export"; iconName: "download"; kind: "ghost"; enabled: backend.sqlInfo !== ""; onClicked: exportDialog.open() }
                }
            }
        }
    }
}
