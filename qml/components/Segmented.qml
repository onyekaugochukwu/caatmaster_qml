import QtQuick

// Pill-style segmented control. model: list of strings.
Rectangle {
    id: root
    property var model: []
    property int currentIndex: 0
    signal activated(int index)
    implicitHeight: 32
    implicitWidth: row.implicitWidth + 6
    radius: theme.t.radiusMd
    color: theme.t.hover
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 2
        Repeater {
            model: root.model
            Rectangle {
                required property int index
                required property string modelData
                readonly property bool on: index === root.currentIndex
                width: Math.max(64, label.implicitWidth + 24); height: 26
                radius: theme.t.radiusSm
                color: on ? theme.t.surface : (ma.containsMouse ? theme.t.pressed : "transparent")
                border.width: on ? 1 : 0
                border.color: theme.t.border
                Text { id: label; anchors.centerIn: parent; text: modelData; font.family: theme.t.fontUi; font.pixelSize: 12
                       font.weight: parent.on ? Font.DemiBold : Font.Medium; color: parent.on ? theme.t.text : theme.t.text2 }
                MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { root.currentIndex = index; root.activated(index) } }
            }
        }
    }
}
