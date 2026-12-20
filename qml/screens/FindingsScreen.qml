import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import "../components"

// Findings: every flag a test raised, across all datasets, with the flagged rows.
Item {
    id: root
    signal openReport(string datasetId, int n)
    property int sel: -1
    readonly property var f: backend.findings[sel] || null
    Connections { target: backend; function onDatasetChanged() { if (root.sel >= backend.findings.length) root.sel = -1 } }
    onVisibleChanged: if (visible && sel < 0 && backend.findings.length) pick(0)
    Component.onCompleted: if (visible && backend.findings.length) pick(0)
    function pick(i) { sel = i; var x = backend.findings[i]; if (x) backend.showFindingRows(x.datasetId, x.column) }

    Rectangle {
        id: list
        width: 340; height: parent.height; color: theme.t.chrome
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 14; spacing: 10
            RowLayout { Layout.fillWidth: true; Layout.leftMargin: 4
                Text { text: "Findings"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 16; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                Chip { text: backend.findings.length + (backend.findings.length === 1 ? " flag" : " flags"); tone: backend.findings.length ? "warning" : "outline" } }
            Text { visible: backend.findings.length === 0; Layout.fillWidth: true; Layout.leftMargin: 4; wrapMode: Text.Wrap
                   text: "Nothing flagged yet. Tests that mark rows (duplicates, outliers, Benford, SoD, IFRS checks…) show their flags here."
                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12 }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
                model: backend.findings
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    width: ListView.view.width; height: 84; radius: theme.t.radiusMd
                    color: index === root.sel ? theme.t.accentSoft : fma.containsMouse ? theme.t.hover : theme.t.surface
                    border.color: index === root.sel ? theme.t.accent : theme.t.border
                    Column { x: 12; y: 10; width: parent.width - 24; spacing: 5
                        RowLayout { width: parent.width
                            Text { text: modelData.label || modelData.column.replace(/_/g, " "); color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold
                                   Layout.fillWidth: true; elide: Text.ElideRight }
                            Text { text: modelData.count.toLocaleString(Qt.locale("en_US"), "f", 0); color: theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.Bold } }
                        RowLayout { width: parent.width; spacing: 6
                            Text { Layout.fillWidth: true; elide: Text.ElideRight; text: modelData.dataset + (modelData.step ? " · step " + modelData.step : "")
                                   + (modelData.owner ? " · " + modelData.owner : ""); color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
                            Chip { text: modelData.overdue ? "Overdue" : !modelData.raised ? "Not raised now" : modelData.status || "New"
                                   tone: modelData.overdue ? "danger" : modelData.status === "New" ? "accent" : modelData.status === "Resolved" || !modelData.raised ? "success"
                                       : modelData.status === "In progress" ? "warning" : "neutral" } }
                        Rectangle { width: parent.width; height: 4; radius: 2; color: theme.t.border
                            Rectangle { width: Math.max(3, parent.width * modelData.share); height: 4; radius: 2; color: theme.t.warning } }
                    }
                    MouseArea { id: fma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.pick(index) }
                }
            }
        }
    }
    ColumnLayout {
        anchors.left: list.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.margins: 20; spacing: 12
        visible: !!root.f
        RowLayout { Layout.fillWidth: true; spacing: 8
            ColumnLayout { spacing: 4
                Text { text: root.f ? (root.f.label || root.f.column.replace(/_/g, " ")) : ""; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 22; font.weight: Font.DemiBold }
                Text { text: !root.f ? "" : root.f.kind === "import" ? root.f.count.toLocaleString(Qt.locale("en_US"), "f", 0) + " rows set aside in " + root.f.dataset + " · " + root.f.detail
                                      : root.f.kind ? root.f.detail
                                      : root.f.count.toLocaleString(Qt.locale("en_US"), "f", 0) + " of " + root.f.total.toLocaleString(Qt.locale("en_US"), "f", 0)
                                      + " rows flagged (" + (root.f.share * 100).toFixed(1) + "%) in " + root.f.dataset
                       color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 13 } }
            Item { Layout.fillWidth: true }
            Btn { visible: !!root.f && root.f.hasReport; text: "Open report"; iconName: "chart"; onClicked: root.openReport(root.f.datasetId, root.f.step) }
        }
        // Findings register: the auditor's follow-up, carried across runs.
        Rectangle {
            Layout.fillWidth: true; implicitHeight: reg.implicitHeight + 24; radius: theme.t.radiusMd
            color: theme.t.surface; border.color: root.f && root.f.overdue ? theme.t.danger : theme.t.border
            property string err: ""
            function set(field, v) { if (!root.f) return; err = backend.updateFinding(root.f.key, field, v) }
            GridLayout { id: reg; x: 12; y: 12; width: parent.width - 24; columns: 4; columnSpacing: 12; rowSpacing: 6
                Text { text: "Status"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Text { text: "Severity"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Text { text: "Owner"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                Text { text: "Due (YYYY-MM-DD)"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 }
                SelectBox { Layout.fillWidth: true; model: backend.findingStatuses
                            currentIndex: root.f ? Math.max(0, backend.findingStatuses.indexOf(root.f.status)) : 0
                            onActivated: parent.parent.set("status", currentText) }
                SelectBox { Layout.fillWidth: true; model: ["", "High", "Medium", "Low"]
                            currentIndex: root.f ? Math.max(0, ["", "High", "Medium", "Low"].indexOf(root.f.severity || "")) : 0
                            onActivated: parent.parent.set("severity", currentText) }
                Field { Layout.fillWidth: true; placeholderText: "Who will fix it"; text: root.f ? root.f.owner || "" : ""
                        onEditingFinished: if (root.f && text !== (root.f.owner || "")) parent.parent.set("owner", text) }
                Field { Layout.fillWidth: true; placeholderText: "2027-03-31"; text: root.f ? root.f.due_date || "" : ""
                        onEditingFinished: if (root.f && text !== (root.f.due_date || "")) parent.parent.set("due_date", text) }
                Field { Layout.columnSpan: 4; Layout.fillWidth: true; placeholderText: "Management's response and agreed action"
                        text: root.f ? root.f.response || "" : ""
                        onEditingFinished: if (root.f && text !== (root.f.response || "")) parent.parent.set("response", text) }
                CheckBox { Layout.columnSpan: 2; text: "Communicate to those charged with governance (ISA 265)"
                           checked: !!(root.f && root.f.communicate); onToggled: parent.parent.set("communicate", checked) }
                Text { Layout.columnSpan: 2; Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; elide: Text.ElideLeft
                       text: parent.parent.err !== "" ? parent.parent.err
                             : !root.f ? "" : root.f.first_seen ? "First seen " + String(root.f.first_seen).substring(0, 10) + " · last "
                               + String(root.f.last_seen || "").substring(0, 10) + (root.f.change ? " · " + (root.f.change > 0 ? "+" : "") + root.f.change + " since" : "")
                             : "New: recorded in the register when the project is saved"
                       color: parent.parent.err !== "" ? theme.t.danger : theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
            }
        }
        DataGrid { Layout.fillWidth: true; Layout.fillHeight: true; model: findingModel; profiles: backend.findingProfiles; showProfiles: false }
    }
    Column {
        visible: !root.f; anchors.centerIn: parent; anchors.horizontalCenterOffset: 170; spacing: 10
        Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "flag"; size: 28; color: theme.t.text3 }
        Text { text: "Select a finding to see its rows"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
    }
}
