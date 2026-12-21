import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C

// Renders an engine analysis report: verdict, summary figures, chart, tables, notes.
C.ScrollView {
    id: root
    property var report: null
    contentWidth: availableWidth
    clip: true
    C.ScrollBar.vertical: ThinScrollBar {}
    readonly property string tone: !report || !report.verdict ? "accent"
        : /^all checks met/i.test(report.verdict) ? "success"
        : /close|acceptable|no |none|pass/i.test(report.verdict) && !/marginal|non|investigate|not met/i.test(report.verdict) ? "success"
        : /marginal/i.test(report.verdict) ? "warning" : "danger"
    ColumnLayout {
        width: root.availableWidth; spacing: 16
        visible: !!root.report
        Rectangle {
            visible: !!root.report && root.report.verdict !== ""
            Layout.fillWidth: true; implicitHeight: 54; radius: theme.t.radiusLg
            color: root.tone === "success" ? theme.t.successSoft : root.tone === "warning" ? theme.t.warningSoft : root.tone === "danger" ? theme.t.dangerSoft : theme.t.accentSoft
            Row { x: 16; anchors.verticalCenter: parent.verticalCenter; spacing: 10
                Icon { name: root.tone === "success" ? "check" : "alert"; size: 18; anchors.verticalCenter: parent.verticalCenter
                       color: root.tone === "success" ? theme.t.successText : root.tone === "warning" ? theme.t.warningText : theme.t.dangerText }
                Text { text: root.report ? root.report.verdict : ""; font.family: theme.t.fontDisplay; font.pixelSize: 15; font.weight: Font.DemiBold
                       color: root.tone === "success" ? theme.t.successText : root.tone === "warning" ? theme.t.warningText : theme.t.dangerText } }
        }
        GridLayout {
            Layout.fillWidth: true; columns: Math.max(2, Math.floor(root.availableWidth / 190)); rowSpacing: 14; columnSpacing: 16
            Repeater {
                model: root.report ? root.report.summary.filter(function(s) { return !/verdict/i.test(s.k) }) : []
                Column {
                    required property var modelData
                    Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 3
                    Text { text: modelData.k; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11; width: parent.width; elide: Text.ElideRight }
                    Text { text: modelData.v; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 15; font.weight: Font.DemiBold; font.features: { "tnum": 1 }
                           width: parent.width; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight }
                }
            }
        }
        BarCompare {
            visible: !!root.report && !!root.report.chart
            Layout.fillWidth: true; Layout.preferredHeight: 250
            labels: root.report && root.report.chart ? root.report.chart.labels : []
            actual: root.report && root.report.chart ? root.report.chart.actual : []
            expected: root.report && root.report.chart ? root.report.chart.expected : []
            actualLabel: root.report && root.report.chart ? root.report.chart.actualLabel : ""
            expectedLabel: root.report && root.report.chart ? root.report.chart.expectedLabel : ""
        }
        Repeater {
            model: root.report ? root.report.tables : []
            ColumnLayout {
                id: tbl
                required property var modelData
                readonly property int ncols: Math.max(1, modelData.columns.length)
                Layout.fillWidth: true; spacing: 8
                RowLayout { Layout.fillWidth: true
                    Text { text: modelData.name; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Text { visible: modelData.total > modelData.rows.length; text: "first " + modelData.rows.length + " of " + modelData.total
                           color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 } }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: tcol.implicitHeight + 2; radius: theme.t.radiusMd; border.color: theme.t.border; color: theme.t.surface; clip: true
                    Column {
                        id: tcol; x: 1; y: 1; width: parent.width - 2
                        Rectangle { width: parent.width; height: 32; color: theme.t.surface2
                            Row { anchors.fill: parent
                                Repeater { model: modelData.columns
                                    Text { required property string modelData; width: tcol.width / tbl.ncols; height: 32
                                           leftPadding: 10; verticalAlignment: Text.AlignVCenter; text: modelData.replace(/_/g, " "); elide: Text.ElideRight
                                           color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: Font.DemiBold } } } }
                        Repeater {
                            model: modelData.rows
                            Rectangle {
                                id: tr
                                required property var modelData
                                required property int index
                                width: tcol.width; height: 28; color: index % 2 ? theme.t.surface2 : theme.t.surface
                                Row { anchors.fill: parent
                                    Repeater { model: tr.modelData
                                        Text { required property string modelData; width: tcol.width / tbl.ncols; height: 28
                                               leftPadding: 10; rightPadding: 6; verticalAlignment: Text.AlignVCenter; text: modelData; elide: Text.ElideRight
                                               color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 12; font.features: { "tnum": 1 } } } }
                            }
                        }
                    }
                }
            }
        }
        Repeater {
            model: root.report ? root.report.notes : []
            Text { required property string modelData; Layout.fillWidth: true; wrapMode: Text.Wrap; text: modelData
                   color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 11 }
        }
        Item { implicitHeight: 8 }
    }
}
