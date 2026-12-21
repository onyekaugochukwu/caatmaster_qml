import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Controls.Basic as C
import "../components"

// Engagement report: pick sections, preview the outline, export HTML/PDF or an Excel workbook.
Item {
    id: root
    property var include: ["overview", "datasets", "trail", "tests", "findings", "register", "charts"]
    function toggle(k) { var a = include.slice(); var i = a.indexOf(k); if (i >= 0) a.splice(i, 1); else a.push(k); include = a }
    FileDialog { id: exportDlg; fileMode: FileDialog.SaveFile; defaultSuffix: "pdf"
                 nameFilters: ["PDF document (*.pdf)", "Web page (*.html)"]
                 onAccepted: backend.exportReport(title.text, author.text, root.include, String(selectedFile)) }
    FileDialog { id: xlsDlg; fileMode: FileDialog.SaveFile; defaultSuffix: "xlsx"; nameFilters: ["Excel workbook (*.xlsx)"]
                 onAccepted: backend.exportAuditWorkbook(String(selectedFile)) }

    Rectangle {
        id: side
        width: 320; height: parent.height; color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 16; spacing: 8
            Text { text: "Report"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold }
            Item { implicitHeight: 4 }
            Text { text: "Title"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: title; Layout.fillWidth: true; text: backend.projectName ? backend.projectName + " · data analytics report" : "" }
            Text { text: "Prepared by"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Field { id: author; Layout.fillWidth: true; text: backend.userName; placeholderText: "Your name"
                    onEditingFinished: backend.setSetting("report/author", text) }
            Item { implicitHeight: 6 }
            Text { text: "Sections"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
            Repeater {
                model: backend.reportSections
                CheckBox { required property var modelData; text: modelData.label; checked: root.include.indexOf(modelData.key) >= 0
                           onClicked: root.toggle(modelData.key) }
            }
            Item { Layout.fillHeight: true }
            Btn { Layout.fillWidth: true; text: "Export PDF or web page"; kind: "primary"; iconName: "download"; enabled: backend.hasProject; onClicked: exportDlg.open() }
            Btn { Layout.fillWidth: true; text: "Export Excel workbook"; iconName: "table"; enabled: backend.hasProject; onClicked: xlsDlg.open() }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: "The workbook holds the audit trail, each test's figures and tables, and the findings."
                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
        }
    }

    // ------------------------------------------------------------ outline preview
    C.ScrollView {
        anchors.left: side.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        contentWidth: availableWidth
        C.ScrollBar.vertical: ThinScrollBar {}
        Card {
            x: Math.max(24, (parent.width - width) / 2); y: 24
            width: Math.min(820, root.width - side.width - 48); height: page.implicitHeight + 72; padding: 36
            ColumnLayout {
                id: page; width: parent.width; spacing: 14
                Text { text: title.text; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 24; font.weight: Font.DemiBold; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: [backend.clientName, "Prepared by " + (author.text || "CaatMaster"), new Date().toLocaleDateString(Qt.locale("en_GB"), "d MMMM yyyy")].filter(function(s){ return !!s }).join("  ·  ")
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.t.border }
                component Sec: ColumnLayout {
                    property string key
                    property string heading
                    default property alias body: inner.data
                    visible: root.include.indexOf(key) >= 0
                    Layout.fillWidth: true; spacing: 8
                    Text { text: parent.heading; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold }
                    ColumnLayout { id: inner; Layout.fillWidth: true; spacing: 6 }
                }
                Sec { key: "overview"; heading: "Engagement overview"
                    Text { text: [backend.projectName, backend.projectInfo.type, (backend.projectInfo.phase || "") + " phase"].filter(function(s){ return !!s }).join(" · ")
                           color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 }
                    Flow { Layout.fillWidth: true; spacing: 6
                        Repeater { model: backend.parameters
                            Chip { required property var modelData; text: modelData.k + " = " + modelData.v; tone: "outline" } } } }
                Sec { key: "datasets"; heading: "Datasets and sources"
                    Repeater { model: backend.datasetNames
                        Text { required property var modelData; text: "•  " + modelData.name + "  ·  " + modelData.rows + " rows"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } } }
                Sec { key: "trail"; heading: "Audit trail"
                    Text { text: "Every step of every dataset, with its parameters, in order. Replayable from source."; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true } }
                Sec { key: "tests"; heading: "Test results · " + backend.testRuns.length
                    Text { visible: backend.testRuns.length === 0; text: "No tests run yet."; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                    Repeater { model: backend.testRuns
                        Text { required property var modelData; text: "•  " + modelData.title + "  ·  " + modelData.dataset + ", step " + modelData.n; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } } }
                Sec { key: "findings"; heading: "Findings · " + backend.findings.length
                    Repeater { model: backend.findings
                        Text { required property var modelData; text: "•  " + (modelData.label || modelData.column.replace(/_/g, " ")) + ": " + modelData.count.toLocaleString(Qt.locale("en_US"), "f", 0) + " in " + modelData.dataset
                               + (modelData.status && modelData.status !== "New" ? "  ·  " + modelData.status + (modelData.owner ? ", " + modelData.owner : "") : "")
                               color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } } }
                Sec { key: "charts"; heading: "Charts · " + backend.pinnedCharts.length
                    Text { visible: backend.pinnedCharts.length === 0; text: "Add charts from the Charts screen."; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
                    Repeater { model: backend.pinnedCharts
                        RowLayout { required property var modelData; Layout.fillWidth: true
                            Text { text: "•  " + modelData.title + "  ·  " + modelData.dataset; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13; Layout.fillWidth: true }
                            Btn { kind: "ghost"; compact: true; iconName: "x"; implicitWidth: 26; onClicked: backend.unpinChart(modelData.id) } } } }
            }
        }
    }
}
