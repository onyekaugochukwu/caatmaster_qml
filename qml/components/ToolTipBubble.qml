import QtQuick

Rectangle {
    id: tip
    property string text: ""
    property bool shown: false
    visible: opacity > 0
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 120 } }
    z: 1000
    width: label.implicitWidth + 16; height: 26; radius: theme.t.radiusSm
    color: theme.t.dark ? "#e8eaed" : "#15181c"
    Text { id: label; anchors.centerIn: parent; text: tip.text; color: theme.t.dark ? "#15181c" : "#ffffff"
           font.family: theme.t.fontUi; font.pixelSize: 12; font.weight: Font.Medium }
}
