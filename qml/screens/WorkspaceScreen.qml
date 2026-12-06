import QtQuick
import QtQuick.Layouts
import "../components"

// Data workspace: datasets, the profiled grid, applied steps and column profile.
Item {
    id: root
    signal splitRequested()

    // ------------------------------------------------------------ datasets
    Rectangle {
        id: datasetsPanel
        width: 232; height: parent.height
        color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 12; anchors.topMargin: 16
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Text { text: "Datasets"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.leftMargin: 4 }
                Item { Layout.fillWidth: true }
                Btn { kind: "secondary"; iconName: "plus"; compact: true; implicitWidth: 28 }
            }
            Field { Layout.fillWidth: true; implicitHeight: 30; placeholderText: "Filter datasets"; leadingIcon: "search"; font.pixelSize: 12 }
            SectionLabel { text: "SOURCES & DERIVED"; Layout.leftMargin: 4; Layout.topMargin: 6 }
            Repeater {
                model: datasetsModel
                Rectangle {
                    required property string name
                    required property string rows
                    required property bool derived
                    required property bool active
                    Layout.fillWidth: true
                    implicitHeight: 34
                    radius: theme.t.radiusMd
                    color: active ? theme.t.accentSoft : dma.containsMouse ? theme.t.hover : "transparent"
                    Row {
                        x: derived ? 22 : 10; anchors.verticalCenter: parent.verticalCenter; spacing: 9
                        Icon { name: derived ? "derived" : "table"; size: 15; color: active ? theme.t.accentText : theme.t.text3; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: name; color: active ? theme.t.accentText : theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13
                               font.weight: active ? Font.DemiBold : Font.Normal; anchors.verticalCenter: parent.verticalCenter }
                    }
                    Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           text: rows; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; font.features: { "tnum": 1 } }
                    MouseArea { id: dma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor }
                }
            }
            Item { Layout.fillHeight: true }
            Card {
                Layout.fillWidth: true; implicitHeight: 62; elevation: 0; padding: 12
                color: theme.t.surface2
                Column { spacing: 4
                    Row { spacing: 7
                        Rectangle { width: 7; height: 7; radius: 4; color: theme.t.success; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: "Engine ready"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold } }
                    Text { text: "Polars · DuckDB · in-process"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 } }
            }
        }
    }

    // ------------------------------------------------------------ inspector
    Rectangle {
        id: inspector
        anchors.right: parent.right
        width: 300; height: parent.height
        color: theme.t.chrome
        Rectangle { width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 16
            spacing: 14
            Segmented { Layout.fillWidth: true; model: ["Steps", "Column", "Flags · 3"]; currentIndex: 0 }
            Repeater {
                model: stepsModel
                Item {
                    required property int n
                    required property string title
                    required property string detail
                    required property bool latest
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: col.implicitHeight + 16
                    Rectangle { x: 10; y: 22; width: 1; height: parent.height - 18; color: theme.t.border; visible: !latest }
                    Rectangle {
                        width: 22; height: 22; radius: 11
                        color: latest ? theme.t.accent : theme.t.surface
                        border.width: latest ? 0 : 1; border.color: theme.t.borderStrong
                        Text { anchors.centerIn: parent; text: n; color: latest ? theme.t.onAccent : theme.t.text2
                               font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: Font.Bold }
                    }
                    Column {
                        id: col
                        x: 34; width: parent.width - 34; spacing: 3
                        Text { text: title; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text { text: detail; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; width: parent.width
                               wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 34; radius: theme.t.radiusMd; color: ama.containsMouse ? theme.t.hover : "transparent"
                border.color: theme.t.borderStrong
                Row { anchors.centerIn: parent; spacing: 6
                    Icon { name: "plus"; size: 13; color: theme.t.text2; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "Add step"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium } }
                MouseArea { id: ama; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border; Layout.topMargin: 4 }
            RowLayout {
                Layout.fillWidth: true
                Text { text: "Amount"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold }
                Chip { text: "1.2 Decimal"; tone: "success" }
                Item { Layout.fillWidth: true }
                Text { text: "log scale"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
            }
            Histogram { Layout.fillWidth: true; Layout.preferredHeight: 64; values: backend.amountHistogram; highlightIndex: 15 }
            GridLayout {
                Layout.fillWidth: true; columns: 3; rowSpacing: 10; columnSpacing: 8
                Repeater {
                    model: backend.amountStats
                    Column {
                        required property var modelData
                        Layout.fillWidth: true; spacing: 2
                        Text { text: modelData.k; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                        Text { text: modelData.v; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.DemiBold; font.features: { "tnum": 1 } }
                    }
                }
            }
            Row { spacing: 6; Layout.topMargin: 2
                Chip { text: "Benford"; tone: "outline" } Chip { text: "Stratify"; tone: "outline" } Chip { text: "Outliers"; tone: "outline" } Chip { text: "MUS sample"; tone: "outline" } }
            Item { Layout.fillHeight: true }
        }
    }

    // ------------------------------------------------------------ main
    Item {
        id: mainArea
        anchors.left: datasetsPanel.right; anchors.right: inspector.left; anchors.top: parent.top; anchors.bottom: parent.bottom
        clip: true
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 20; anchors.bottomMargin: 14
        spacing: 12

        RowLayout {
            Layout.fillWidth: true; spacing: 8
            ColumnLayout { spacing: 6
                Text { text: backend.datasetName; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 23; font.weight: Font.DemiBold; font.letterSpacing: -0.3 }
                Row { spacing: 6
                    Chip { text: backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows"; tone: "outline" }
                    Chip { text: backend.columnCount + " columns"; tone: "outline" }
                    Chip { text: backend.flagSummary; tone: "warning"; iconName: "flag" } } }
            Item { Layout.fillWidth: true }
            Btn { iconName: "refresh"; implicitWidth: 34 }
            Btn { text: "Split column"; iconName: "split"; onClicked: root.splitRequested() }
            Btn { text: "Run test"; kind: "primary"; iconName: "play"; trailingIcon: "chevron-down" }
        }
        Tabs { Layout.fillWidth: true; model: ["Data", "Profile", "Lineage", "SQL"]; currentIndex: 0 }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Rectangle {
                implicitWidth: tools.implicitWidth + 6; implicitHeight: 34; radius: theme.t.radiusMd
                color: theme.t.surface; border.color: theme.t.border
                Row { id: tools; anchors.centerIn: parent; spacing: 0
                    Repeater {
                        model: [["Columns", "columns"], ["Rows", "rows"], ["Text", "text"], ["Date", "calendar"], ["Number", "hash"]]
                        Btn { required property var modelData; kind: "ghost"; compact: true; text: modelData[0]; iconName: modelData[1]; trailingIcon: "chevron-down" }
                    }
                }
            }
            Btn { kind: "ghost"; iconName: "undo"; compact: true; implicitWidth: 30; enabled: backend.stepCount > 0; onClicked: backend.undoStep() }
            Item { Layout.fillWidth: true }
            Chip { text: "Opening balance excluded"; tone: "accent"; iconName: "filter" }
        }
        DataGrid {
            id: grid
            Layout.fillWidth: true; Layout.fillHeight: true
            model: gridModel
            profiles: backend.columnProfiles
            selectedRow: 5
            Timer { id: revealTimer; interval: 60
                onTriggered: { var h = backend.highlightedColumns; if (h.length) grid.revealColumn(h[h.length - 1]) } }
            Connections { target: backend; function onDatasetChanged() { revealTimer.restart() } }
            Component.onCompleted: revealTimer.restart()
        }
        RowLayout {
            Layout.fillWidth: true
            Text { text: "Rows 1–" + Math.min(500, backend.rowCount) + " of " + backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0) + "   ·   Step " + backend.stepCount
                   color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Item { Layout.fillWidth: true }
            Segmented { model: ["Compact", "Comfortable"]; currentIndex: grid.compact ? 0 : 1; onActivated: function(i) { grid.compact = i === 0 } }
            Text { visible: false; text: backend.selectionSummary; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.features: { "tnum": 1 } }
        }
    }
    }
}
