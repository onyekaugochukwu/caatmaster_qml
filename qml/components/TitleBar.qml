import QtQuick
import QtQuick.Window

// Frameless window title bar: brand, breadcrumb, command search, theme, window controls.
Rectangle {
    id: root
    property var crumbs: []
    property var window
    signal searchRequested()
    height: 46
    color: theme.t.chrome
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
    DragHandler { target: null; onActiveChanged: if (active && root.window) root.window.startSystemMove() }
    TapHandler { onDoubleTapped: if (root.window) root.window.visibility = root.window.visibility === Window.Maximized ? Window.Windowed : Window.Maximized }

    Row {
        x: 14; anchors.verticalCenter: parent.verticalCenter; spacing: 12
        Rectangle { width: 26; height: 26; radius: 8; color: theme.t.accent; anchors.verticalCenter: parent.verticalCenter
            Icon { anchors.centerIn: parent; name: "check"; size: 15; color: theme.t.onAccent; stroke: 3 } }
        Text { text: "CaatMaster"; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 14; font.weight: Font.DemiBold
               anchors.verticalCenter: parent.verticalCenter }
        Rectangle { width: 1; height: 18; color: theme.t.border; anchors.verticalCenter: parent.verticalCenter }
        Repeater {
            model: root.crumbs
            Row {
                required property int index
                required property string modelData
                spacing: 10; anchors.verticalCenter: parent.verticalCenter
                Text { visible: index > 0; text: "/"; color: theme.t.borderStrong; font.family: theme.t.fontUi; font.pixelSize: 13 }
                Text { text: modelData; color: index === root.crumbs.length - 1 ? theme.t.text : theme.t.text2
                       font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: index === root.crumbs.length - 1 ? Font.DemiBold : Font.Normal }
            }
        }
    }

    Rectangle {
        id: search
        width: 320; height: 30
        anchors.right: rightGroup.left; anchors.rightMargin: 16; anchors.verticalCenter: parent.verticalCenter
        radius: theme.t.radiusMd
        color: sma.containsMouse ? theme.t.pressed : theme.t.hover
        border.color: theme.t.border
        Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 8
            Icon { name: "search"; size: 14; color: theme.t.text3; anchors.verticalCenter: parent.verticalCenter }
            Text { text: "Search or run a command…"; color: theme.t.text3; font.family: theme.t.fontUi; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter } }
        Kbd { text: "Ctrl K"; anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter }
        MouseArea { id: sma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.searchRequested() }
    }

    Row {
        id: rightGroup
        anchors.right: parent.right; height: parent.height; spacing: 10
        SelectBox {
            width: 150; height: 30; anchors.verticalCenter: parent.verticalCenter
            model: theme.names; textRole: "label"; valueRole: "key"
            Component.onCompleted: currentIndex = indexOfValue(theme.name)
            onActivated: theme.setTheme(currentValue)
        }
        Row { spacing: 6; anchors.verticalCenter: parent.verticalCenter
            Rectangle { width: 6; height: 6; radius: 3; color: theme.t.success; anchors.verticalCenter: parent.verticalCenter }
            Text { text: "Saved"; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12 } }
        Rectangle { width: 28; height: 28; radius: 14; color: theme.t.accentSoft; anchors.verticalCenter: parent.verticalCenter
            Text { anchors.centerIn: parent; text: "AO"; color: theme.t.accentText; font.family: theme.t.fontUi; font.pixelSize: 11; font.weight: Font.DemiBold } }
        Row {
            height: parent.height
            Repeater {
                model: [{ i: "minus", a: 0 }, { i: "square", a: 1 }, { i: "x", a: 2 }]
                Rectangle {
                    required property var modelData
                    width: 46; height: parent.height
                    color: wm.containsMouse ? (modelData.a === 2 ? "#e81123" : theme.t.hover) : "transparent"
                    Icon { anchors.centerIn: parent; name: modelData.i; size: modelData.a === 1 ? 11 : 13
                           color: wm.containsMouse && modelData.a === 2 ? "#ffffff" : theme.t.text2; stroke: 1.5 }
                    MouseArea { id: wm; anchors.fill: parent; hoverEnabled: true
                        onClicked: { if (!root.window) return
                            if (modelData.a === 0) root.window.showMinimized()
                            else if (modelData.a === 1) root.window.visibility = root.window.visibility === Window.Maximized ? Window.Windowed : Window.Maximized
                            else root.window.close() } }
                }
            }
        }
    }
}
