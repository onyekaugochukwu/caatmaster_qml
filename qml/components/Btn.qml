import QtQuick
import QtQuick.Templates as T

// kind: "primary" | "secondary" | "ghost" | "danger" | "soft"
T.Button {
    id: control
    property string kind: "secondary"
    property string iconName: ""
    property string trailingIcon: ""
    property string shortcutText: ""
    property bool compact: false
    implicitHeight: compact ? 28 : 34
    implicitWidth: Math.max(implicitHeight, row.implicitWidth + (text.length ? (compact ? 20 : 28) : 0))
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    readonly property color fg: kind === "primary" || kind === "danger" ? theme.t.onAccent
                              : kind === "soft" ? theme.t.accentText : theme.t.text
    readonly property color base: kind === "primary" ? theme.t.accent
                                : kind === "danger" ? theme.t.danger
                                : kind === "soft" ? theme.t.accentSoft
                                : kind === "ghost" ? "transparent" : theme.t.surface

    background: Rectangle {
        radius: theme.t.radiusMd
        color: !control.enabled ? theme.t.surface2
             : control.down ? (control.kind === "primary" ? theme.t.accentPressed : theme.t.pressed)
             : control.hovered ? (control.kind === "primary" ? theme.t.accentHover
                                 : control.kind === "soft" ? theme.t.selectedStrong : theme.t.hover)
             : control.base
        border.width: control.kind === "secondary" || control.visualFocus ? 1 : 0
        border.color: control.visualFocus ? theme.t.accent : theme.t.borderStrong
        Behavior on color { ColorAnimation { duration: 90 } }
    }
    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 7
            Icon { visible: control.iconName !== ""; name: control.iconName; size: control.compact ? 13 : 14
                   color: control.enabled ? control.fg : theme.t.disabled; anchors.verticalCenter: parent.verticalCenter
                   stroke: control.iconName === "play" ? 0 : 2 }
            Text {
                visible: control.text.length > 0
                text: control.text
                color: control.enabled ? control.fg : theme.t.disabled
                font.family: theme.t.fontUi
                font.pixelSize: control.compact ? 12 : 13
                font.weight: control.kind === "primary" || control.kind === "danger" ? Font.DemiBold : Font.Medium
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                visible: control.shortcutText !== ""
                text: control.shortcutText
                color: control.fg; opacity: 0.7
                font.family: theme.t.fontUi; font.pixelSize: 11
                anchors.verticalCenter: parent.verticalCenter
            }
            Icon { visible: control.trailingIcon !== ""; name: control.trailingIcon; size: 12
                   color: control.kind === "primary" ? control.fg : theme.t.text3; anchors.verticalCenter: parent.verticalCenter; stroke: 2.2 }
        }
    }
}
