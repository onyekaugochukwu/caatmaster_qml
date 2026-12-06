import QtQuick
import QtQuick.Layouts
import "../components"

Modal {
    id: root
    width: 560; height: 470
    title: "New project"
    subtitle: "An engagement holds its datasets, steps, tests and parameters"
    iconName: "plus"
    onOpened: { name.text = ""; client.text = ""; name.forceActiveFocus() }
    function create() {
        backend.newProject(name.text, client.text, type.currentText.toLowerCase(), phase.model[phase.currentIndex])
        close()
    }
    footer: [
        Btn { text: "Cancel"; onClicked: root.close() },
        Btn { text: "Create project"; kind: "primary"; iconName: "check"; enabled: name.text.trim() !== ""; onClicked: root.create() }
    ]
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 8
        Text { text: "Project name"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        Field { id: name; Layout.fillWidth: true; placeholderText: "e.g. FY2026 GL Audit"; onAccepted: if (text.trim() !== "") root.create() }
        Item { implicitHeight: 6 }
        Text { text: "Client"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        Field { id: client; Layout.fillWidth: true; placeholderText: "e.g. Acme Foods Plc" }
        Item { implicitHeight: 6 }
        Text { text: "Engagement type"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        SelectBox { id: type; Layout.fillWidth: true; model: ["Financial audit", "Internal audit", "Forensic review", "IT audit", "Compliance review"] }
        Item { implicitHeight: 6 }
        Text { text: "Phase"; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        Segmented { id: phase; model: ["planning", "fieldwork", "review", "reporting"] }
        Item { Layout.fillHeight: true }
    }
}
