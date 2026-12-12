import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Controls.Basic as C
import "../components"

// Pick a file, then check it before anything is loaded: every record in the
// file is counted, rows that can't be read are listed with their line and
// reason, and the detected format and column types are shown. Import adds
// the dataset; rows that couldn't be read are set aside only if the auditor
// says so, and are then listed as a finding.
Item {
    id: root
    property string path: ""
    property var sheets: []
    readonly property var info: backend.importInfo
    readonly property bool confirming: confirm.visible
    readonly property bool isText: !!info && (info.kind === "csv" || info.kind === "text" || /\.(csv|tsv|txt|dat)$/i.test(root.path))
    readonly property bool hasError: !!info && !!info.error
    readonly property int rejected: info && info.rejected ? info.rejected : 0
    readonly property string tone: hasError ? "danger" : rejected > 0 || (info && info.passes === false) ? "warning" : "success"
    function n(x) { return Number(x || 0).toLocaleString(Qt.locale("en_US"), "f", 0) }
    function start() { fileDialog.open() }
    function startWith(p) {
        root.path = p
        root.sheets = backend.excelSheets(p)
        encodingBox.currentIndex = 0; delimBox.currentIndex = 0; headerBox.currentIndex = 0
        inspect()
        tabs.currentIndex = root.rejected > 0 ? 2 : 0
        confirm.open()
    }
    function inspect() {
        var enc = ["", "utf-8", "cp1252", "utf-16", "latin-1"][encodingBox.currentIndex]
        var del = ["", "comma", "tab", "semicolon", "pipe"][delimBox.currentIndex]
        var hdr = ["auto", "yes", "no"][headerBox.currentIndex]
        backend.inspectImport(root.path, root.sheets.length > 1 ? sheet.currentText : "", enc, del, hdr)
    }
    function fileName(p) { var s = decodeURIComponent(String(p)); return s.substring(Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\")) + 1) }

    FileDialog {
        id: fileDialog
        title: "Import data"
        nameFilters: ["All supported files (*.csv *.tsv *.txt *.dat *.xlsx *.xls *.xlsm *.json *.jsonl *.parquet)", "CSV files (*.csv *.tsv)",
                      "Excel workbooks (*.xlsx *.xls *.xlsm)", "Text files (*.txt *.dat)", "JSON files (*.json *.jsonl)", "Parquet files (*.parquet)"]
        onAccepted: root.startWith(String(selectedFile))
    }

    Modal {
        id: confirm
        parent: root.parent
        width: Math.min(980, parent ? parent.width - 80 : 980); height: Math.min(700, parent ? parent.height - 60 : 700)
        title: "Import " + root.fileName(root.path)
        subtitle: "Every record is counted before anything is loaded"
        iconName: "upload"
        onOpened: { dsName.text = root.fileName(root.path).replace(/\.[^.]+$/, ""); dsName.forceActiveFocus(); dsName.selectAll() }
        footerNote: root.hasError ? "Nothing can be imported from this file as it is."
                   : root.rejected > 0 ? "Rows that can't be read stay with the dataset and are listed under Findings." : ""
        footer: [
            Btn { text: "Cancel"; onClicked: confirm.close() },
            Btn { text: root.rejected > 0 ? "Import, set aside " + root.n(root.rejected) + (root.rejected === 1 ? " row" : " rows") : "Import"
                  kind: "primary"; iconName: "upload"; enabled: !root.hasError && !!root.info && root.info.reconciles === true
                  onClicked: if (backend.importInspected(dsName.text, root.rejected > 0)) confirm.close() }
        ]
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 20; spacing: 12

            RowLayout { Layout.fillWidth: true; spacing: 12
                ColumnLayout { Layout.fillWidth: true; spacing: 6
                    Text { text: "File"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium }
                    Rectangle { Layout.fillWidth: true; implicitHeight: 34; radius: theme.t.radiusMd; color: theme.t.surface2; border.color: theme.t.border
                        Icon { x: 10; anchors.verticalCenter: parent.verticalCenter; name: "file"; size: 15; color: theme.t.accentText }
                        Text { x: 32; width: parent.width - 42; anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideMiddle
                               text: decodeURIComponent(String(root.path).replace("file://", "")); color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12 } } }
                ColumnLayout { visible: root.sheets.length > 1; spacing: 6
                    Text { text: "Worksheet"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium }
                    SelectBox { id: sheet; implicitWidth: 180; model: root.sheets; onActivated: root.inspect() } }
                ColumnLayout { spacing: 6
                    Text { text: "Dataset name"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium }
                    Field { id: dsName; implicitWidth: 240 } }
            }

            // Completeness, first.
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 64; radius: theme.t.radiusMd
                color: root.tone === "success" ? theme.t.successSoft : root.tone === "warning" ? theme.t.warningSoft : theme.t.dangerSoft
                readonly property color fg: root.tone === "success" ? theme.t.successText : root.tone === "warning" ? theme.t.warningText : theme.t.dangerText
                Icon { id: bannerIcon; x: 16; anchors.verticalCenter: parent.verticalCenter; size: 22; color: parent.fg; stroke: 2.2
                       name: root.tone === "success" ? "check" : "alert" }
                Column { x: 50; width: parent.width - 66; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                    Text { width: parent.width; elide: Text.ElideRight; color: parent.parent.fg; font.family: theme.t.fontUi; font.pixelSize: 15; font.weight: Font.DemiBold
                           text: root.hasError ? "This file can't be imported safely" : (root.info ? root.info.statement || "" : "") }
                    Text { width: parent.width; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12
                           text: root.hasError ? root.info.error
                                 : root.rejected > 0 ? root.n(root.rejected) + (root.rejected === 1 ? " row can't" : " rows can't") + " be read. Each is listed under Rejected with its line and reason; fix the file, or import and set them aside."
                                 : root.info && root.info.passes === false ? "The data contract isn't met. See Notes."
                                 : "Every record in the file loads." + (root.info && root.info.blank ? " " + root.n(root.info.blank) + " blank lines were skipped." : "") }
                }
            }

            // Detected format, with overrides for text files.
            RowLayout { Layout.fillWidth: true; spacing: 8; visible: !!root.info && !root.hasError || root.isText
                Chip { visible: !!root.info && !!root.info.encoding; text: root.info ? root.info.encoding || "" : ""; tone: "outline" }
                Chip { visible: !!root.info && !!root.info.delimiter; text: root.info ? (root.info.delimiter || "") + " separated" : ""; tone: "outline" }
                Chip { visible: !!root.info && root.info.header !== undefined && root.isText; text: root.info && root.info.header ? "header row" : "no header row"; tone: "outline" }
                Chip { visible: !!root.info && !!root.info.lineEnding; text: root.info ? root.info.lineEnding + " line endings" : ""; tone: "outline" }
                Item { Layout.fillWidth: true }
                Text { visible: root.isText; text: "Read as"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
                SelectBox { id: encodingBox; visible: root.isText; implicitWidth: 140; model: ["Auto encoding", "UTF-8", "Windows-1252", "UTF-16", "Latin-1"]; onActivated: root.inspect() }
                SelectBox { id: delimBox; visible: root.isText; implicitWidth: 130; model: ["Auto separator", "Comma", "Tab", "Semicolon", "Pipe"]; onActivated: root.inspect() }
                SelectBox { id: headerBox; visible: root.isText; implicitWidth: 150; model: ["Auto header", "First row is header", "No header row"]; onActivated: root.inspect() }
            }

            Tabs { id: tabs; Layout.fillWidth: true
                   model: ["Preview", "Columns · " + (root.info && root.info.columns ? root.info.columns.length : 0),
                           "Rejected · " + root.n(root.rejected), "Notes · " + (root.info && root.info.warnings ? root.info.warnings.length + (root.info.contract ? root.info.contract.length : 0) : 0)] }

            StackLayout {
                Layout.fillWidth: true; Layout.fillHeight: true
                currentIndex: tabs.currentIndex

                DataGrid { model: importPreviewModel; profiles: backend.importProfiles; showProfiles: false }

                ListView {
                    clip: true; spacing: 0; model: root.info && root.info.columns ? root.info.columns : []
                    C.ScrollBar.vertical: ThinScrollBar {}
                    delegate: Rectangle {
                        required property var modelData
                        width: ListView.view.width; height: Math.max(40, noteText.implicitHeight + 20); color: "transparent"
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
                        Text { x: 8; width: 220; anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight; text: modelData.name
                               color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
                        Chip { x: 236; anchors.verticalCenter: parent.verticalCenter; text: modelData.type; tone: modelData.type === "text" ? "outline" : "accent" }
                        Text { id: noteText; x: 340; width: parent.width - 350; anchors.verticalCenter: parent.verticalCenter; wrapMode: Text.Wrap
                               text: modelData.note; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                    }
                }

                Item {
                    Text { visible: root.rejected === 0; anchors.centerIn: parent; text: "No rejected rows"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                    ListView {
                        anchors.fill: parent; clip: true; model: root.info && root.info.rejects ? root.info.rejects : []
                        C.ScrollBar.vertical: ThinScrollBar {}
                        footer: Text { visible: root.rejected > 500; width: ListView.view ? ListView.view.width : 0; topPadding: 10
                                       text: "First 500 of " + root.n(root.rejected) + " shown. All are kept with the dataset."
                                       color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
                        delegate: Rectangle {
                            required property var modelData
                            width: ListView.view.width; height: rawText.implicitHeight + reasonText.implicitHeight + 22; color: "transparent"
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
                            Text { x: 8; y: 10; width: 80; text: "Line " + root.n(modelData.line); color: theme.t.warningText
                                   font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.DemiBold }
                            Text { id: reasonText; x: 96; y: 10; width: parent.width - 106; wrapMode: Text.Wrap; text: modelData.reason
                                   color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12 }
                            Text { id: rawText; x: 96; y: reasonText.y + reasonText.implicitHeight + 4; width: parent.width - 106
                                   wrapMode: Text.WrapAnywhere; maximumLineCount: 3; elide: Text.ElideRight; text: modelData.raw; textFormat: Text.PlainText
                                   color: theme.t.text2; font.family: theme.t.fontMono; font.pixelSize: 12 }
                        }
                    }
                }

                ListView {
                    clip: true; spacing: 8
                    model: (root.info && root.info.contract ? root.info.contract.map(function(c) { return (c.passed ? "Met: " : "NOT met: ") + c.name + (c.detail ? " (" + c.detail + ")" : "") }) : [])
                           .concat(root.info && root.info.warnings ? root.info.warnings : [])
                    C.ScrollBar.vertical: ThinScrollBar {}
                    delegate: Text { required property var modelData; width: ListView.view.width; wrapMode: Text.Wrap; text: "•  " + modelData
                                     color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                }
            }
        }
    }
}
