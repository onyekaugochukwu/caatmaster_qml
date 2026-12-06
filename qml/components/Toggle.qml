import QtQuick
import QtQuick.Templates as T

T.Switch {
    id: control
    implicitWidth: 36; implicitHeight: 20
    hoverEnabled: true
    indicator: Rectangle {
        width: 36; height: 20; radius: 10
        color: control.checked ? theme.t.accent : theme.t.borderStrong
        Behavior on color { ColorAnimation { duration: 120 } }
        Rectangle {
            width: 16; height: 16; radius: 8; y: 2
            x: control.checked ? parent.width - width - 2 : 2
            color: "#ffffff"
            Behavior on x { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
        }
    }
    contentItem: Item {}
}
