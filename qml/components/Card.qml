import QtQuick

Item {
    id: root
    default property alias content: inner.data
    property alias color: bg.color
    property alias border: bg.border
    property real radius: theme.t.radiusLg
    property int elevation: 1
    property int padding: 16
    Shadow { anchors.fill: parent; radius: root.radius; level: root.elevation; visible: root.elevation > 0 }
    Rectangle {
        id: bg
        anchors.fill: parent
        radius: root.radius
        color: theme.t.surface
        border.color: theme.t.border
    }
    Item { id: inner; anchors.fill: parent; anchors.margins: root.padding }
}
