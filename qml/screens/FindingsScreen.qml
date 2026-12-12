import QtQuick
import QtQuick.Layouts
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
                    width: ListView.view.width; height: 76; radius: theme.t.radiusMd
                    color: index === root.sel ? theme.t.accentSoft : fma.containsMouse ? theme.t.hover : theme.t.surface
                    border.color: index === root.sel ? theme.t.accent : theme.t.border
                    Column { x: 12; y: 10; width: parent.width - 24; spacing: 5
                        RowLayout { width: parent.width
                            Text { text: modelData.label || modelData.column.replace(/_/g, " "); color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold
                                   Layout.fillWidth: true; elide: Text.ElideRight }
                            Text { text: modelData.count.toLocaleString(Qt.locale("en_US"), "f", 0); color: theme.t.warningText; font.family: theme.t.fontUi; font.pixelSize: 14; font.weight: Font.Bold } }
                        Text { text: modelData.dataset + (modelData.step ? " · step " + modelData.step : ""); color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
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
        DataGrid { Layout.fillWidth: true; Layout.fillHeight: true; model: findingModel; profiles: backend.findingProfiles; showProfiles: false }
    }
    Column {
        visible: !root.f; anchors.centerIn: parent; anchors.horizontalCenterOffset: 170; spacing: 10
        Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "flag"; size: 28; color: theme.t.text3 }
        Text { text: "Select a finding to see its rows"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 13 }
    }
}
