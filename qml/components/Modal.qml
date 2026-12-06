import QtQuick
import QtQuick.Templates as T

// Centered dialog with scrim, header (icon chip, title, subtitle, close),
// body (default content) and a footer slot.
T.Popup {
    id: root
    property string title: ""
    property string subtitle: ""
    property string iconName: "sliders"
    default property alias body: bodyItem.data
    property alias footer: footerItem.data
    property string footerNote: ""
    modal: true
    dim: true
    closePolicy: T.Popup.CloseOnEscape
    anchors.centerIn: T.Overlay.overlay
    padding: 0
    T.Overlay.modal: Rectangle { color: theme.t.scrim }
    enter: Transition {
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 140 }
        NumberAnimation { property: "scale"; from: 0.98; to: 1; duration: 160; easing.type: Easing.OutCubic }
    }
    background: Item {
        Shadow { anchors.fill: parent; level: 3; radius: 14 }
        Rectangle { anchors.fill: parent; radius: 14; color: theme.t.surface; border.color: theme.t.border }
    }
    contentItem: Item {
        Item {
            id: header
            width: parent.width; height: 68
            Rectangle { x: 20; anchors.verticalCenter: parent.verticalCenter; width: 36; height: 36; radius: 10; color: theme.t.accentSoft
                Icon { anchors.centerIn: parent; name: root.iconName; size: 18; color: theme.t.accentText; stroke: 2 } }
            Column {
                x: 68; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                Text { text: root.title; color: theme.t.text; font.family: theme.t.fontDisplay; font.pixelSize: 17; font.weight: Font.DemiBold }
                Text { text: root.subtitle; color: theme.t.text2; font.family: theme.t.fontUi; font.pixelSize: 12; visible: text !== "" }
            }
            Btn { kind: "ghost"; iconName: "x"; compact: true; width: 30; anchors.right: parent.right; anchors.rightMargin: 16
                  anchors.verticalCenter: parent.verticalCenter; onClicked: root.close() }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.t.border }
        }
        Item { id: bodyItem; anchors.top: header.bottom; anchors.bottom: footerBar.top; width: parent.width }
        Item {
            id: footerBar
            anchors.bottom: parent.bottom; width: parent.width; height: 60
            Rectangle { width: parent.width; height: 1; color: theme.t.border }
            Text { x: 20; anchors.verticalCenter: parent.verticalCenter; text: root.footerNote; color: theme.t.text2
                   font.family: theme.t.fontUi; font.pixelSize: 12 }
            Row { id: footerItem; anchors.right: parent.right; anchors.rightMargin: 20; anchors.verticalCenter: parent.verticalCenter; spacing: 8 }
        }
    }
}
