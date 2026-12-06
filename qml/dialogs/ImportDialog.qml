import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import "../components"

// Pick a file (native dialog), then choose the sheet and the dataset name.
Item {
    id: root
    property string path: ""
    property var sheets: []
    readonly property bool confirming: confirm.visible
    function start() { fileDialog.open() }
    function startWith(p) { root.path = p; root.sheets = backend.excelSheets(p); confirm.open() }
    function fileName(p) { var s = decodeURIComponent(String(p)); return s.substring(Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\")) + 1) }

    FileDialog {
        id: fileDialog
        title: "Import data"
        nameFilters: ["All supported files (*.csv *.txt *.dat *.xlsx *.xls *.xlsm *.json *.parquet)", "CSV files (*.csv)",
                      "Excel workbooks (*.xlsx *.xls *.xlsm)", "Text files (*.txt *.dat)", "JSON files (*.json)", "Parquet files (*.parquet)"]
        onAccepted: root.startWith(String(selectedFile))
    }

    Modal {
        id: confirm
        parent: root.parent
        width: 560; height: root.sheets.length > 1 ? 400 : 330
        title: "Import " + root.fileName(root.path)
        subtitle: "Becomes a dataset in " + (backend.hasProject ? backend.projectName : "a new project")
        iconName: "upload"
        onOpened: { dsName.text = root.fileName(root.path).replace(/\.[^.]+$/, ""); dsName.forceActiveFocus(); dsName.selectAll() }
        footer: [
            Btn { text: "Cancel"; onClicked: confirm.close() },
            Btn { text: "Import"; kind: "primary"; iconName: "upload"
                  onClicked: { confirm.close(); backend.importFile(root.path, root.sheets.length > 1 ? sheet.currentText : "", dsName.text) } }
        ]
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 24; spacing: 8
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 52; radius: theme.t.radiusMd; color: theme.t.surface2; border.color: theme.t.border
                Icon { x: 14; anchors.verticalCenter: parent.verticalCenter; name: "file"; size: 20; color: theme.t.accentText }
                Column { x: 44; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 60; spacing: 2
                    Text { text: root.fileName(root.path); color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Text { text: decodeURIComponent(String(root.path).replace("file://", "")); color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; elide: Text.ElideMiddle; width: parent.width } }
            }
            Item { implicitHeight: 6 }
            Text { visible: root.sheets.length > 1; text: "Worksheet"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            SelectBox { id: sheet; visible: root.sheets.length > 1; Layout.fillWidth: true; model: root.sheets }
            Item { implicitHeight: 6; visible: root.sheets.length > 1 }
            Text { text: "Dataset name"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: dsName; Layout.fillWidth: true }
            Item { Layout.fillHeight: true }
        }
    }
}
