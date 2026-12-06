import QtQuick

Item {
    id: root
    property string message: ""
    property string kind: "success"
    function show(msg, k) { message = msg; kind = k || "success"; opacity = 1; hideTimer.restart() }
    width: row.implicitWidth + 32; height: 42
    opacity: 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: 160 } }
    Timer { id: hideTimer; interval: 3500; onTriggered: root.opacity = 0 }
    Shadow { anchors.fill: parent; level: 2; radius: 10 }
    Rectangle { anchors.fill: parent; radius: 10; color: theme.t.dark ? "#e8eaed" : "#15181c" }
    Row {
        id: row; anchors.centerIn: parent; spacing: 10
        Rectangle { width: 20; height: 20; radius: 10; anchors.verticalCenter: parent.verticalCenter
                    color: root.kind === "error" ? theme.t.danger : root.kind === "info" ? theme.t.accent : theme.t.success
                    Icon { anchors.centerIn: parent; name: root.kind === "error" ? "x" : "check"; size: 12; color: "#ffffff"; stroke: 3 } }
        Text { text: root.message; color: theme.t.dark ? "#15181c" : "#ffffff"; font.family: theme.t.fontUi; font.pixelSize: 13
               font.weight: Font.Medium; anchors.verticalCenter: parent.verticalCenter }
    }
}
