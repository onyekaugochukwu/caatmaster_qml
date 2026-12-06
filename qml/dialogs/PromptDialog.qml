import QtQuick
import QtQuick.Layouts
import "../components"

// Small confirm / text-input dialog. Set title, message, (inputLabel), then open().
Modal {
    id: root
    property string message: ""
    property string inputLabel: ""
    property alias inputText: input.text
    property string confirmText: "OK"
    property bool danger: false
    signal accepted(string text)
    width: 480; height: inputLabel !== "" ? 280 : 230
    iconName: danger ? "alert" : "edit"
    onOpened: if (inputLabel !== "") { input.forceActiveFocus(); input.selectAll() }
    footer: [
        Btn { text: "Cancel"; onClicked: root.close() },
        Btn { text: root.confirmText; kind: root.danger ? "danger" : "primary"; onClicked: { root.close(); root.accepted(input.text) } }
    ]
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 8
        Text { visible: root.message !== ""; Layout.fillWidth: true; text: root.message; wrapMode: Text.Wrap; color: theme.t.text2
               font.family: theme.t.fontUi; font.pixelSize: 13; lineHeight: 1.3 }
        Text { visible: root.inputLabel !== ""; text: root.inputLabel; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13; font.weight: Font.Medium }
        Field { id: input; visible: root.inputLabel !== ""; Layout.fillWidth: true; onAccepted: { root.close(); root.accepted(text) } }
        Item { Layout.fillHeight: true }
    }
}
