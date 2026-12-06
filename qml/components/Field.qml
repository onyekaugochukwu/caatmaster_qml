import QtQuick
import QtQuick.Templates as T

T.TextField {
    id: control
    property bool mono: false
    property string leadingIcon: ""
    implicitHeight: 34
    implicitWidth: 200
    leftPadding: leadingIcon !== "" ? 32 : 10
    rightPadding: 10
    color: theme.t.text
    placeholderTextColor: theme.t.text3
    selectionColor: theme.t.accentSoft
    selectedTextColor: theme.t.text
    font.family: mono ? theme.t.fontMono : theme.t.fontUi
    font.pixelSize: 13
    verticalAlignment: TextInput.AlignVCenter
    hoverEnabled: true
    background: Rectangle {
        radius: theme.t.radiusMd
        color: control.enabled ? theme.t.surface : theme.t.surface2
        border.width: 1
        border.color: control.activeFocus ? theme.t.accent : control.hovered ? theme.t.text3 : theme.t.borderStrong
        Rectangle {   // focus ring
            anchors.fill: parent; anchors.margins: -3; radius: parent.radius + 3
            color: "transparent"; border.width: 3; border.color: theme.t.accentSoft
            visible: control.activeFocus; z: -1
        }
        Text {
            x: control.leftPadding; anchors.verticalCenter: parent.verticalCenter
            visible: control.length === 0 && !control.preeditText
            text: control.placeholderText; color: theme.t.text3; font: control.font
        }
        Icon { visible: control.leadingIcon !== ""; name: control.leadingIcon; size: 14; color: theme.t.text3
               anchors.left: parent.left; anchors.leftMargin: 10; anchors.verticalCenter: parent.verticalCenter }
    }
}
