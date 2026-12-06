import QtQuick
import "../components"

Modal {
    id: root
    property var report: null
    width: Math.min(900, parent ? parent.width - 120 : 900); height: Math.min(720, parent ? parent.height - 80 : 720)
    title: report ? report.title : ""
    subtitle: backend.datasetName
    iconName: "chart"
    footer: [ Btn { text: "Close"; kind: "primary"; onClicked: root.close() } ]
    ReportView { anchors.fill: parent; anchors.margins: 24; report: root.report }
}
