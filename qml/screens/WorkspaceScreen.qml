import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Data workspace: datasets, the profiled grid, applied steps and column profile.
Item {
    id: root
    signal splitRequested()
    signal operationRequested(string op, var preset)
    signal importRequested()
    signal renameRequested(string id, string name)
    signal deleteRequested(string id, string name)
    signal sqlRequested()

    // operations grouped for the toolbar menus
    readonly property var groups: [
        { label: "Columns", icon: "columns", cats: ["column", "split", "pivot"] },
        { label: "Rows", icon: "rows", cats: ["table"] },
        { label: "Text", icon: "text", cats: ["text"] },
        { label: "Number", icon: "hash", cats: ["math"] },
        { label: "Date", icon: "calendar", cats: ["datetime"] },
        { label: "Analyze", icon: "chart", cats: ["statistics"] },
        { label: "More", icon: "more", cats: ["ml", "financial", "ai"] }
    ]
    function menuItems(cats) {
        var out = [], ops = backend.operations, last = ""
        for (var c = 0; c < cats.length; c++)
            for (var i = 0; i < ops.length; i++) {
                var o = ops[i]
                if (o.category !== cats[c]) continue
                if (cats.length > 1 && last !== o.category) { out.push({ header: o.categoryLabel }); last = o.category }
                out.push({ key: o.id, label: o.name, hint: o.kind === "dataset" ? "new dataset" : o.kind === "specific" ? "wizard" : "" })
            }
        return out
    }
    function auditItems() {
        var out = [], ops = backend.operations
        for (var i = 0; i < ops.length; i++) if (ops[i].category === "audit") out.push({ key: ops[i].id, label: ops[i].name, icon: "flag" })
        out.push({ separator: true })
        var extra = ["stratification", "sampling", "aging_analysis", "trend_analysis", "ml_anomaly_iforest"]
        for (var j = 0; j < ops.length; j++) if (extra.indexOf(ops[j].id) >= 0) out.push({ key: ops[j].id, label: ops[j].name, icon: "chart" })
        return out
    }

    MenuPopup { id: opMenu; searchable: true; menuWidth: 280; onTriggered: function(key) { root.operationRequested(key, {}) } }
    MenuPopup { id: testMenu; menuWidth: 270; onTriggered: function(key) { root.operationRequested(key, {}) } }
    MenuPopup {
        id: dsMenu
        property string dsId: ""
        property string dsName: ""
        property string dsKind: ""
        items: [
            { key: "open", label: "Open", icon: "table" },
            { key: "rename", label: "Rename…", icon: "edit" },
            { key: "duplicate", label: "Duplicate", icon: "copy" },
            { key: "sql", label: "Query with SQL", icon: "code" },
            { separator: true },
            { key: "rebuild", label: "Rebuild from parents", icon: "refresh", disabled: dsMenu.dsKind !== "derived" },
            dsMenu.dsKind === "snapshot" ? { key: "unfreeze", label: "Rebuild on refresh", icon: "derived" }
                                         : { key: "freeze", label: "Keep as snapshot", icon: "pin", disabled: dsMenu.dsKind !== "derived" },
            { separator: true },
            { key: "delete", label: "Delete dataset", icon: "trash", danger: true }
        ]
        onTriggered: function(key) {
            if (key === "open") backend.selectDataset(dsId)
            else if (key === "rename") root.renameRequested(dsId, dsName)
            else if (key === "duplicate") backend.duplicateDataset(dsId)
            else if (key === "sql") { backend.selectDataset(dsId); root.sqlRequested() }
            else if (key === "delete") root.deleteRequested(dsId, dsName)
            else if (key === "rebuild") backend.rebuildDataset(dsId)
            else if (key === "freeze") backend.setSnapshot(dsId, true)
            else if (key === "unfreeze") backend.setSnapshot(dsId, false)
        }
    }
    MenuPopup {
        id: colMenu
        property string col: ""
        menuWidth: 230
        items: [
            { header: colMenu.col },
            { key: "sortAsc", label: "Sort ascending", icon: "arrow-up" },
            { key: "sortDesc", label: "Sort descending", icon: "arrow-down" },
            { key: "filter", label: "Filter rows…", icon: "filter" },
            { separator: true },
            { key: "rename", label: "Rename…", icon: "edit" },
            { key: "type", label: "Change type…", icon: "hash" },
            { key: "split", label: "Split column…", icon: "split" },
            { key: "inspect", label: "Show profile", icon: "chart" },
            { separator: true },
            { key: "remove", label: "Remove column", icon: "trash", danger: true }
        ]
        onTriggered: function(key) {
            var c = colMenu.col
            if (key === "sortAsc" || key === "sortDesc") backend.applyOperation("sort_column", { column: c, ascending: key === "sortAsc" }, false, "")
            else if (key === "filter") root.operationRequested("filter_rows", { column: c })
            else if (key === "rename") root.operationRequested("column_rename", { column: c, new_name: c })
            else if (key === "type") root.operationRequested("change_dtype", { column: c })
            else if (key === "split") root.splitRequested()
            else if (key === "inspect") { backend.setInspectColumn(c); inspectorTabs.currentIndex = 1 }
            else if (key === "remove") backend.applyOperation("choose_columns", { action: "remove", columns_to_remove: [c] }, false, "")
        }
    }

    // ------------------------------------------------------------ datasets
    Rectangle {
        id: datasetsPanel
        width: 240; height: parent.height
        color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 12; anchors.topMargin: 16
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Text { text: "Datasets"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.leftMargin: 4 }
                Text { text: backend.datasetCount; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12; visible: backend.datasetCount > 0 }
                Item { Layout.fillWidth: true }
                Btn { kind: "secondary"; iconName: "upload"; compact: true; implicitWidth: 28; onClicked: root.importRequested()
                      ToolTipBubble { text: "Import data"; shown: parent.hovered && !screenshotMode; y: 34 } }
            }
            Field { id: dsFilter; Layout.fillWidth: true; implicitHeight: 30; placeholderText: "Filter datasets"; leadingIcon: "search"; font.pixelSize: 12 }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true; spacing: 2; boundsBehavior: Flickable.StopAtBounds
                model: datasetsModel
                delegate: Rectangle {
                    id: dsRow
                    required property string id
                    required property string name
                    required property string rows
                    required property bool derived
                    required property bool active
                    required property int depth
                    required property string kind
                    required property bool stale
                    readonly property bool shown: dsFilter.text === "" || name.toLowerCase().indexOf(dsFilter.text.toLowerCase()) >= 0
                    width: ListView.view.width
                    height: shown ? 34 : 0; visible: shown
                    radius: theme.t.radiusMd
                    color: active ? theme.t.accentSoft : dma.containsMouse ? theme.t.hover : "transparent"
                    Row {
                        x: 10 + Math.min(depth, 4) * 14; anchors.verticalCenter: parent.verticalCenter; spacing: 9
                        width: parent.width - x - rowsT.implicitWidth - 20
                        Icon { name: kind === "snapshot" ? "pin" : derived || kind === "derived" ? "derived" : "table"; size: 15
                               color: stale ? theme.t.warningText : active ? theme.t.accentText : theme.t.text3; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: name; color: active ? theme.t.accentText : theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13
                               font.weight: active ? Font.DemiBold : Font.Normal; anchors.verticalCenter: parent.verticalCenter
                               elide: Text.ElideRight; width: parent.width - 24 - (stale ? 12 : 0) }
                        Rectangle { visible: stale; width: 6; height: 6; radius: 3; color: theme.t.warning; anchors.verticalCenter: parent.verticalCenter }
                    }
                    Text { id: rowsT; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           visible: !dma.containsMouse; text: rows; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; font.features: { "tnum": 1 } }
                    MouseArea { id: dma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                        onClicked: function(m) {
                            if (m.button === Qt.RightButton) { dsMenu.dsId = dsRow.id; dsMenu.dsName = dsRow.name; dsMenu.dsKind = dsRow.kind; dsMenu.openAt(mapToItem(root, m.x, m.y).x, mapToItem(root, m.x, m.y).y) }
                            else backend.selectDataset(dsRow.id) } }
                    Btn { visible: dma.containsMouse || dsMenu.visible && dsMenu.dsId === dsRow.id; kind: "ghost"; compact: true; iconName: "more"; implicitWidth: 26; implicitHeight: 26
                          anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter
                          onClicked: { dsMenu.dsId = dsRow.id; dsMenu.dsName = dsRow.name; dsMenu.dsKind = dsRow.kind; dsMenu.openBelow(this) } }
                }
            }
            Card {
                Layout.fillWidth: true; implicitHeight: 62; elevation: 0; padding: 12
                color: theme.t.surface2
                Column { spacing: 4
                    Row { spacing: 7
                        Rectangle { width: 7; height: 7; radius: 4; color: backend.busy !== "" ? theme.t.warning : theme.t.success; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: backend.busy !== "" ? backend.busy : "Engine ready"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold } }
                    Text { text: "Polars · DuckDB · in-process"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 } }
            }
        }
    }

    // ------------------------------------------------------------ inspector
    Rectangle {
        id: inspector
        anchors.right: parent.right
        width: 304; height: parent.height
        color: theme.t.chrome
        visible: backend.hasDataset
        Rectangle { width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 16
            spacing: 14
            Segmented { id: inspectorTabs; Layout.fillWidth: true; model: ["Steps · " + backend.stepCount, "Column"]; currentIndex: 0 }

            // ---------------- steps
            ListView {
                id: stepsList
                visible: inspectorTabs.currentIndex === 0
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true; boundsBehavior: Flickable.StopAtBounds
                model: stepsModel
                C.ScrollBar.vertical: ThinScrollBar {}
                footer: Item {
                    width: stepsList.width; height: 54
                    Rectangle {
                        y: 10; width: parent.width; height: 34; radius: theme.t.radiusMd; color: ama.containsMouse ? theme.t.hover : "transparent"
                        border.color: theme.t.borderStrong
                        Row { anchors.centerIn: parent; spacing: 6
                            Icon { name: "plus"; size: 13; color: theme.t.text2; anchors.verticalCenter: parent.verticalCenter }
                            Text { text: "Add step"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium } }
                        MouseArea { id: ama; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: { opMenu.items = root.menuItems(["column", "split", "pivot", "table", "text", "math", "datetime", "statistics", "audit", "ml", "financial", "ai", "sql"]); opMenu.openBelow(this) } }
                    }
                }
                delegate: Item {
                    id: st
                    required property int n
                    required property string title
                    required property string detail
                    required property bool latest
                    required property bool on
                    required property bool isSource
                    required property string rows
                    required property string rowNote
                    required property string rowLevel
                    required property int index
                    width: ListView.view.width
                    height: col.implicitHeight + 18
                    opacity: on ? 1 : 0.5
                    Rectangle { x: 10; y: 22; width: 1; height: parent.height - 18; color: theme.t.border; visible: !latest }
                    Rectangle {
                        width: 22; height: 22; radius: 11
                        color: latest ? theme.t.accent : theme.t.surface
                        border.width: latest ? 0 : 1; border.color: theme.t.borderStrong
                        Text { visible: !st.isSource; anchors.centerIn: parent; text: n; color: latest ? theme.t.onAccent : theme.t.text2
                               font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: Font.Bold }
                        Icon { visible: st.isSource; anchors.centerIn: parent; name: "database"; size: 12; color: latest ? theme.t.onAccent : theme.t.text2 }
                    }
                    MouseArea { id: sma; anchors.fill: parent; hoverEnabled: true }
                    Column {
                        id: col
                        x: 34; width: parent.width - 34; spacing: 3
                        Text { text: title; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold
                               width: parent.width - (actions.visible ? actions.width + 4 : 0); elide: Text.ElideRight
                               font.strikeout: !st.on }
                        Text { text: detail; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; width: parent.width
                               wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight }
                        Text { visible: st.rows !== ""; text: st.rows; width: parent.width; elide: Text.ElideRight
                               color: st.rowLevel === "warning" ? theme.t.warningText : theme.t.text3
                               font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: st.rowLevel === "warning" ? Font.DemiBold : Font.Normal }
                        Text { visible: st.rowNote !== ""; text: st.rowNote; width: parent.width; wrapMode: Text.Wrap
                               color: st.rowLevel === "warning" ? theme.t.warningText : theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                    }
                    Row {
                        id: actions
                        visible: !st.isSource && (sma.containsMouse || hovered)
                        property bool hovered: false
                        anchors.right: parent.right; y: -4; spacing: 0
                        Btn { kind: "ghost"; compact: true; implicitWidth: 24; implicitHeight: 24; iconName: "chart"
                              visible: backend.stepsWithReports.indexOf(st.n) >= 0
                              onHoveredChanged: actions.hovered = hovered; onClicked: backend.openStepReport(backend.datasetId, st.n) }
                        Btn { kind: "ghost"; compact: true; implicitWidth: 24; implicitHeight: 24; iconName: st.on ? "eye" : "eye-off"
                              onHoveredChanged: actions.hovered = hovered; onClicked: backend.setStepEnabled(st.n, !st.on) }
                        Btn { kind: "ghost"; compact: true; implicitWidth: 24; implicitHeight: 24; iconName: "arrow-up"; enabled: st.n > 1
                              onHoveredChanged: actions.hovered = hovered; onClicked: backend.moveStep(st.n, -1) }
                        Btn { kind: "ghost"; compact: true; implicitWidth: 24; implicitHeight: 24; iconName: "arrow-down"; enabled: !st.latest
                              onHoveredChanged: actions.hovered = hovered; onClicked: backend.moveStep(st.n, 1) }
                        Btn { kind: "ghost"; compact: true; implicitWidth: 24; implicitHeight: 24; iconName: "trash"
                              onHoveredChanged: actions.hovered = hovered; onClicked: backend.deleteStep(st.n) }
                    }
                }
            }

            // ---------------- column profile
            ColumnLayout {
                visible: inspectorTabs.currentIndex === 1
                Layout.fillWidth: true; Layout.fillHeight: true; spacing: 14
                SelectBox { Layout.fillWidth: true; model: backend.columnNames
                    currentIndex: backend.columnNames.indexOf(backend.inspectColumn)
                    hint: backend.inspectKind === "num" ? "Number" : backend.inspectKind === "date" ? "Date" : backend.inspectKind === "bool" ? "True/false" : "Text"
                    onActivated: backend.setInspectColumn(currentText) }
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: backend.inspectKind === "num" ? "Distribution" : "Most common values"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Text { text: backend.inspectKind === "num" ? "log scale" : "top 18"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                }
                Histogram { Layout.fillWidth: true; Layout.preferredHeight: 64; values: backend.inspectHistogram; highlightIndex: -1 }
                GridLayout {
                    Layout.fillWidth: true; columns: 3; rowSpacing: 10; columnSpacing: 8
                    Repeater {
                        model: backend.inspectStats
                        Column {
                            required property var modelData
                            Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 2
                            Text { text: modelData.k; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                            Text { text: modelData.v; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold; font.features: { "tnum": 1 }
                                   width: parent.width; elide: Text.ElideRight }
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
                Text { text: "Top values"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold }
                Repeater {
                    model: backend.inspectTopValues
                    Item {
                        required property var modelData
                        Layout.fillWidth: true; implicitHeight: 22
                        Rectangle { width: parent.width * modelData.share; height: parent.height; radius: 4; color: theme.t.accentSoft }
                        Text { x: 6; anchors.verticalCenter: parent.verticalCenter; text: modelData.value; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12
                               width: parent.width - 70; elide: Text.ElideRight }
                        Text { anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; text: modelData.count
                               color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11; font.features: { "tnum": 1 } }
                    }
                }
                Flow { Layout.fillWidth: true; spacing: 6; Layout.topMargin: 4
                    Repeater {
                        model: backend.inspectKind === "num"
                               ? [["Benford", "audit_benford_law"], ["Stratify", "stratification"], ["Outliers", "audit_outlier_detection"], ["Round numbers", "audit_round_numbers"]]
                               : [["Duplicates", "audit_duplicate_detection"], ["Filter", "filter_rows"], ["Group summary", "group_summary"]]
                        Rectangle {
                            required property var modelData
                            width: qt.implicitWidth + 20; height: 24; radius: 12; color: qma.containsMouse ? theme.t.hover : "transparent"; border.color: theme.t.border
                            Text { id: qt; anchors.centerIn: parent; text: modelData[0]; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: Font.Medium }
                            MouseArea { id: qma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: { var c = backend.inspectColumn; var p = { column: c, columns: [c], group_columns: [c] }
                                             root.operationRequested(modelData[1], p) } }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
            }
        }
    }

    // ------------------------------------------------------------ main
    Item {
        id: mainArea
        anchors.left: datasetsPanel.right; anchors.right: backend.hasDataset ? inspector.left : parent.right
        anchors.top: parent.top; anchors.bottom: parent.bottom
        clip: true

        // empty state
        Column {
            visible: !backend.hasDataset
            anchors.centerIn: parent; spacing: 14; width: 420
            Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 56; height: 56; radius: 16; color: theme.t.accentSoft
                Icon { anchors.centerIn: parent; name: "upload"; size: 26; color: theme.t.accentText } }
            Text { anchors.horizontalCenter: parent.horizontalCenter; text: backend.hasProject ? "Import your first dataset" : "No project open"
                   color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 20; font.weight: Font.DemiBold }
            Text { width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                   text: "CSV, Excel, JSON, Parquet or fixed-width text. The original file is never changed: every transformation is recorded as a step you can undo or replay."
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13; lineHeight: 1.3 }
            Row { anchors.horizontalCenter: parent.horizontalCenter; spacing: 8
                Btn { text: "Import data"; kind: "primary"; iconName: "upload"; onClicked: root.importRequested() }
                Btn { text: "Open sample project"; iconName: "sparkle"; visible: !backend.hasProject; onClicked: backend.openSampleProject() } }
        }

    ColumnLayout {
        visible: backend.hasDataset
        anchors.fill: parent
        anchors.margins: 20; anchors.bottomMargin: 14
        spacing: 12

        RowLayout {
            Layout.fillWidth: true; spacing: 8
            ColumnLayout { spacing: 6; Layout.fillWidth: true
                Text { text: backend.datasetName; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 23; font.weight: Font.DemiBold; font.letterSpacing: -0.3
                       elide: Text.ElideRight; Layout.fillWidth: true }
                Row { spacing: 6
                    Chip { text: backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows"; tone: "outline" }
                    Chip { text: backend.columnCount + " columns"; tone: "outline" }
                    Chip { visible: backend.stepCount > 0; text: backend.stepCount + (backend.stepCount === 1 ? " step" : " steps"); tone: "accent"; iconName: "layers" }
                    Chip { visible: backend.flagSummary !== ""; text: backend.flagSummary; tone: "warning"; iconName: "flag" }
                    Chip { visible: backend.completeness !== ""; text: backend.completeness; tone: backend.completenessTone
                           iconName: backend.completenessTone === "success" ? "check" : "alert" } } }
            Btn { iconName: "refresh"; implicitWidth: 34; visible: backend.canRefresh; onClicked: backend.refreshFromSource()
                  ToolTipBubble { text: backend.datasetKind === "derived" ? "Rebuild from its parents, then everything made from it"
                                        : "Re-read the source file, replay the steps, and rebuild everything made from it"
                                  shown: parent.hovered && !screenshotMode; y: 40; x: -260 } }
            Btn { text: "Split column"; iconName: "split"; onClicked: root.splitRequested() }
            Btn { id: testBtn; text: "Run test"; kind: "primary"; iconName: "play"; trailingIcon: "chevron-down"
                  onClicked: { testMenu.items = root.auditItems(); testMenu.openBelow(testBtn) } }
        }
        Rectangle {
            visible: backend.staleNote !== ""; Layout.fillWidth: true; implicitHeight: 44; radius: theme.t.radiusMd; color: theme.t.warningSoft
            Icon { x: 14; anchors.verticalCenter: parent.verticalCenter; name: "alert"; size: 16; color: theme.t.warningText }
            Text { x: 40; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 180; elide: Text.ElideRight
                   text: backend.staleNote + " The data shown may not match it."; color: theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 13 }
            Btn { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; compact: true
                  text: "Update"; iconName: "refresh"; onClicked: backend.rebuildDataset(backend.datasetId) }
        }
        Tabs { id: viewTabs; Layout.fillWidth: true; model: ["Data", "Profile"]; currentIndex: 0 }
        RowLayout {
            visible: viewTabs.currentIndex === 0
            Layout.fillWidth: true; spacing: 8
            Rectangle {
                implicitWidth: tools.implicitWidth + 6; implicitHeight: 34; radius: theme.t.radiusMd
                color: theme.t.surface; border.color: theme.t.border
                Row { id: tools; anchors.centerIn: parent; spacing: 0
                    Repeater {
                        model: root.groups
                        Btn { required property var modelData; kind: "ghost"; compact: true; text: modelData.label; iconName: modelData.icon; trailingIcon: "chevron-down"
                              visible: mainArea.width > 760 || ["Analyze", "More"].indexOf(modelData.label) < 0
                              onClicked: { opMenu.items = root.menuItems(modelData.cats); opMenu.openBelow(this) } }
                    }
                }
            }
            Btn { kind: "ghost"; iconName: "undo"; compact: true; implicitWidth: 30; enabled: backend.stepCount > 0; onClicked: backend.undoStep()
                  ToolTipBubble { text: "Undo last step (Ctrl Z)"; shown: parent.hovered && !screenshotMode; y: 34 } }
            Item { Layout.fillWidth: true }
        }
        DataGrid {
            id: grid
            visible: viewTabs.currentIndex === 0
            Layout.fillWidth: true; Layout.fillHeight: true
            model: gridModel
            profiles: backend.columnProfiles
            activeColumn: inspectorTabs.currentIndex === 1 ? backend.inspectColumn : ""
            onHeaderClicked: function(c, name) { backend.setInspectColumn(name) }
            onHeaderMenu: function(c, name, item) { colMenu.col = name; colMenu.openBelow(item) }
            Timer { id: revealTimer; interval: 60
                onTriggered: { var h = backend.highlightedColumns; if (h.length) grid.revealColumn(h[h.length - 1]) } }
            Connections { target: backend; function onDatasetChanged() { revealTimer.restart() } }
            Component.onCompleted: revealTimer.restart()
        }
        // ---------------- profile view
        C.ScrollView {
            visible: viewTabs.currentIndex === 1
            Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
            C.ScrollBar.vertical: ThinScrollBar {}
            Flow {
                width: parent.width; spacing: 12
                Repeater {
                    model: backend.columnProfiles
                    Card {
                        required property var modelData
                        width: Math.floor((parent.width - 24) / 3); height: 104; padding: 14
                        Column { spacing: 8; width: parent.width
                            Row { spacing: 8
                                Chip { text: modelData.badge; tone: modelData.kind === "num" ? "success" : modelData.kind === "date" ? "warning" : modelData.kind === "bool" ? "accent" : "neutral" }
                                Text { text: modelData.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                            Rectangle { width: parent.width; height: 4; radius: 2; color: theme.t.border
                                Rectangle { width: parent.width * modelData.valid; height: 4; radius: 2; color: theme.t.success } }
                            Text { text: Math.round(modelData.valid * 100) + "% filled · " + modelData.note; color: modelData.warn ? theme.t.warningText : theme.t.text2
                                   font.family: theme.t.fontUi; font.pixelSize: 12 }
                        }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: { backend.setInspectColumn(modelData.name); inspectorTabs.currentIndex = 1 } }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Text { text: backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows   ·   " + (backend.stepCount === 0 ? "Source data" : "After step " + backend.stepCount)
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Item { Layout.fillWidth: true }
            Segmented { model: ["Compact", "Comfortable"]; currentIndex: grid.compact ? 0 : 1; onActivated: function(i) { grid.compact = i === 0 } }
        }
    }
    }
}
