import QtQuick
import QtQuick.Templates as T

T.ScrollBar {
    id: control
    implicitWidth: 10; implicitHeight: 10
    padding: 2
    minimumSize: 0.05
    visible: control.size < 1.0
    contentItem: Rectangle {
        implicitWidth: 6; implicitHeight: 6; radius: 3
        color: control.pressed ? theme.t.text3 : theme.t.borderStrong
        opacity: control.policy === T.ScrollBar.AlwaysOn || control.active || control.hovered ? 1 : 0.55
    }
}
