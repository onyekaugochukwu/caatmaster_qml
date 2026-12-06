import QtQuick
import QtQuick.Templates as T

T.CheckBox {
    id: control
    property string description: ""
    implicitHeight: Math.max(20, label.implicitHeight)
    implicitWidth: 18 + 10 + label.implicitWidth
    hoverEnabled: true
    indicator: Rectangle {
        width: 18; height: 18; radius: 5
        y: 1
        color: control.checked ? theme.t.accent : theme.t.surface
        border.width: control.checked ? 0 : 1
        border.color: control.hovered ? theme.t.accent : theme.t.borderStrong
        Icon { anchors.centerIn: parent; visible: control.checked; name: "check"; size: 13; color: theme.t.onAccent; stroke: 3 }
    }
    contentItem: Column {
        id: label
        leftPadding: 28
        spacing: 2
        Text { text: control.text; color: theme.t.text; font.family: theme.t.fontUi; font.pixelSize: 13 }
        Text { visible: control.description !== ""; text: control.description; color: theme.t.text3
               font.family: theme.t.fontUi; font.pixelSize: 12 }
    }
}
