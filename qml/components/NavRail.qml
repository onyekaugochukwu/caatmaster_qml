import QtQuick

// Icon rail on the far left. items: [{key, label, icon, badge}]
Rectangle {
    id: root
    property var items: []
    property var bottomItems: []
    property string current: ""
    signal activated(string key)
    width: 60
    color: theme.t.chrome
    Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.t.border }

    component RailButton: Item {
        id: rb
        required property var item
        width: 60; height: 46
        readonly property bool on: item.key === root.current
        Rectangle {
            anchors.centerIn: parent; width: 40; height: 40; radius: theme.t.radiusLg - 2
            color: rb.on ? theme.t.accentSoft : (ma.containsMouse ? theme.t.hover : "transparent")
            Icon { anchors.centerIn: parent; name: rb.item.icon; size: 19
                   color: rb.on ? theme.t.accentText : (ma.containsMouse ? theme.t.text : theme.t.text2) }
            Rectangle {
                visible: !!rb.item.badge
                anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 3
                width: Math.max(16, bt.implicitWidth + 8); height: 16; radius: 8
                color: theme.t.warning
                Text { id: bt; anchors.centerIn: parent; text: rb.item.badge || ""; color: theme.t.dark ? "#0d0f12" : "#ffffff"
                       font.family: theme.t.fontUi; font.pixelSize: 10; font.weight: Font.Bold }
            }
        }
        Rectangle { visible: rb.on; x: 0; anchors.verticalCenter: parent.verticalCenter; width: 3; height: 18; radius: 2; color: theme.t.accent }
        MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: root.activated(rb.item.key) }
        ToolTipBubble { text: rb.item.label; shown: ma.containsMouse && !screenshotMode; x: 54; anchors.verticalCenter: parent.verticalCenter }
    }

    Column {
        anchors.top: parent.top; anchors.topMargin: 8
        Repeater { model: root.items; RailButton { required property var modelData; item: modelData } }
    }
    Column {
        anchors.bottom: parent.bottom; anchors.bottomMargin: 8
        Repeater { model: root.bottomItems; RailButton { required property var modelData; item: modelData } }
    }
}
