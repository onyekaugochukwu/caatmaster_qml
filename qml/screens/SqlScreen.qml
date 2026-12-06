import QtQuick
import QtQuick.Layouts
import "../components"

// SQL editor over the engine's DuckDB service.
Item {
    id: root
    Component.onCompleted: backend.runSql(editor.text)

    // ------------------------------------------------------------ schema
    Rectangle {
        id: schema
        width: 272; height: parent.height
        color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 12; anchors.topMargin: 14
            spacing: 10
            Segmented { Layout.fillWidth: true; model: ["Schema", "Saved", "History"] }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 34; radius: theme.t.radiusMd; color: theme.t.accentSoft
                Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                    Icon { name: "chevron-down"; size: 13; color: theme.t.accentText; stroke: 2.2; anchors.verticalCenter: parent.verticalCenter }
                    Icon { name: "table"; size: 15; color: theme.t.accentText; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: "gl_journal_fy2026"; color: theme.t.accentText; font.family: theme.t.fontMono; font.pixelSize: 12; font.weight: Font.DemiBold; anchors.verticalCenter: parent.verticalCenter } }
                Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                       text: backend.rowCount.toLocaleString(Qt.locale("en_US"), "f", 0); color: theme.t.accentText; font.family: theme.t.fontUi; font.pixelSize: 11 }
            }
            Repeater {
                model: backend.schemaColumns
                Rectangle {
                    required property var modelData
                    Layout.fillWidth: true; implicitHeight: 28; radius: theme.t.radiusSm
                    color: cma.containsMouse ? theme.t.hover : "transparent"
                    Text { x: 40; anchors.verticalCenter: parent.verticalCenter; text: modelData.name; color: theme.t.text
                           font.family: theme.t.fontMono; font.pixelSize: 12 }
                    Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           text: modelData.type; color: theme.t.text3; font.family: theme.t.fontMono; font.pixelSize: 11 }
                    MouseArea { id: cma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onDoubleClicked: editor.textEdit.insert(editor.textEdit.cursorPosition, modelData.name) }
                }
            }
            Repeater {
                model: ["vendor_master", "user_access_list", "leases_ifrs16"]
                Rectangle {
                    required property string modelData
                    Layout.fillWidth: true; implicitHeight: 32; radius: theme.t.radiusMd; color: "transparent"
                    Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                        Icon { name: "chevron-right"; size: 13; color: theme.t.text3; stroke: 2.2; anchors.verticalCenter: parent.verticalCenter }
                        Icon { name: "table"; size: 15; color: theme.t.text3; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: modelData; color: theme.t.text; font.family: theme.t.fontMono; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
                }
            }
            Item { Layout.fillHeight: true }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
            RowLayout { Layout.fillWidth: true
                Text { text: "Parameters"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                Text { text: "Edit"; color: theme.t.accentText; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium } }
            Repeater {
                model: backend.parameters
                Rectangle {
                    required property var modelData
                    Layout.fillWidth: true; implicitHeight: 32; radius: theme.t.radiusMd; color: theme.t.surface; border.color: theme.t.border
                    Text { x: 10; anchors.verticalCenter: parent.verticalCenter; text: "{{" + modelData.k + "}}"; color: theme.t.param
                           font.family: theme.t.fontMono; font.pixelSize: 11 }
                    Text { anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                           text: modelData.v; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold; font.features: { "tnum": 1 } }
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
                model: [["SoD above threshold", true], ["Weekend postings", false], ["Round amounts", false]]
                Rectangle {
                    required property var modelData
                    implicitWidth: qt.implicitWidth + (modelData[1] ? 46 : 28); implicitHeight: 32; radius: theme.t.radiusMd
                    color: modelData[1] ? theme.t.surface : "transparent"
                    border.color: modelData[1] ? theme.t.border : "transparent"
                    Row { anchors.centerIn: parent; spacing: 8
                        Rectangle { visible: modelData[1]; width: 6; height: 6; radius: 3; color: theme.t.accent; anchors.verticalCenter: parent.verticalCenter }
                        Text { id: qt; text: modelData[0]; color: modelData[1] ? theme.t.text : theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12
                               font.weight: modelData[1] ? Font.DemiBold : Font.Medium }
                        Icon { visible: modelData[1]; name: "x"; size: 11; color: theme.t.text3; anchors.verticalCenter: parent.verticalCenter } }
                }
            }
            Btn { kind: "ghost"; iconName: "plus"; compact: true; implicitWidth: 28 }
            Item { Layout.fillWidth: true }
            Text { text: "Querying "; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
            Text { text: "gl_journal_fy2026"; color: theme.t.text; font.family: theme.t.fontMono; font.pixelSize: 12; font.weight: Font.DemiBold }
            Chip { text: "DuckDB"; tone: "outline" }
        }

        Card {   // editor
            Layout.fillWidth: true; Layout.preferredHeight: 290; padding: 0
            Item {
                anchors.fill: parent
                Row {
                    x: 12; y: 10; spacing: 8
                    Btn { text: "Run"; kind: "primary"; iconName: "play"; shortcutText: "Ctrl ↵"; onClicked: backend.runSql(editor.text) }
                    Btn { text: "Format"; iconName: "sliders" }
                    Btn { text: "Ask AI"; iconName: "sparkle"; kind: "soft" }
                }
                Row {
                    anchors.right: parent.right; anchors.rightMargin: 12; y: 10; spacing: 8
                    Btn { text: "Save as test"; iconName: "save"; kind: "ghost" }
                    Btn { iconName: "history"; kind: "ghost"; implicitWidth: 34 }
                }
                CodeEditor {
                    id: editor
                    x: 12; y: 54; width: parent.width - 24; height: parent.height - 66
                    text: "-- Self-approved journals at or above the SoD threshold\nSELECT JE_ID, Posting_Date, Account, Amount,\n       Posted_By, Approved_By\nFROM   gl_journal_fy2026\nWHERE  Posted_By = Approved_By\n  AND  ABS(Amount) >= {{sod_threshold}}\nORDER  BY Amount DESC;"
                    Shortcut { sequences: ["Ctrl+Return", "Ctrl+Enter"]; onActivated: backend.runSql(editor.text) }
                }
            }
        }

        Card {   // results
            Layout.fillWidth: true; Layout.fillHeight: true; padding: 0
            ColumnLayout {
                anchors.fill: parent; spacing: 0
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 14; Layout.rightMargin: 14; Layout.topMargin: 2
                    Tabs { Layout.preferredWidth: 300; model: ["Results  " + backend.sqlRowCount, "Messages", "Chart"] }
                    Item { Layout.fillWidth: true }
                    Text { text: backend.sqlInfo; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                }
                Rectangle {
                    visible: backend.sqlError !== ""
                    Layout.fillWidth: true; Layout.margins: 14; implicitHeight: 44; radius: theme.t.radiusMd; color: theme.t.dangerSoft
                    Row { x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                        Icon { name: "alert"; size: 15; color: theme.t.dangerText; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: backend.sqlError; color: theme.t.dangerText; font.family: theme.t.fontMono; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
                }
                DataGrid {
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 12; Layout.topMargin: 8
                    model: sqlModel; profiles: backend.sqlColumnProfiles; showProfiles: false
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
                RowLayout {
                    Layout.fillWidth: true; Layout.margins: 12; spacing: 8
                    Text { text: "Use these results"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                    Btn { text: "Create dataset"; kind: "primary"; iconName: "plus" }
                    Btn { text: "Flag rows in source"; iconName: "flag" }
                    Btn { text: "Save as reusable test"; iconName: "save" }
                    Item { Layout.fillWidth: true }
                    Btn { text: "Export"; iconName: "download"; kind: "ghost" }
                }
            }
        }
    }
}
