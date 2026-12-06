import QtQuick

// Underline tabs.
Item {
    id: root
    property var model: []
    property int currentIndex: 0
    signal activated(int index)
    implicitHeight: 38
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
    Row {
        spacing: 22
        height: parent.height
        Repeater {
            model: root.model
            Item {
                required property int index
                required property string modelData
                width: t.implicitWidth; height: root.height
                Text { id: t; anchors.verticalCenter: parent.verticalCenter; anchors.verticalCenterOffset: -1
                       text: modelData; font.family: theme.t.fontUi; font.pixelSize: 13
                       font.weight: index === root.currentIndex ? Font.DemiBold : Font.Medium
                       color: index === root.currentIndex ? theme.t.text : (ma.containsMouse ? theme.t.text : theme.t.text2) }
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 2; radius: 1
                            color: index === root.currentIndex ? theme.t.accent : "transparent" }
                MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: { root.currentIndex = index; root.activated(index) } }
            }
        }
    }
}
