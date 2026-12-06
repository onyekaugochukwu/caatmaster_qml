import QtQuick

Rectangle {
    property string text: ""
    implicitWidth: t.implicitWidth + 10; implicitHeight: 18
    radius: 4; color: theme.t.surface; border.color: theme.t.borderStrong
    Text { id: t; anchors.centerIn: parent; text: parent.text; font.family: theme.t.fontUi; font.pixelSize: 11; color: theme.t.text2 }
}
