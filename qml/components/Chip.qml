import QtQuick

// tone: "neutral" | "accent" | "success" | "warning" | "danger" | "outline"
Rectangle {
    id: root
    property string text: ""
    property string tone: "neutral"
    property string iconName: ""
    property bool strong: tone !== "neutral" && tone !== "outline"
    readonly property color fg: tone === "accent" ? theme.t.accentText : tone === "success" ? theme.t.successText
                              : tone === "warning" ? theme.t.warningText : tone === "danger" ? theme.t.dangerText : theme.t.text2
    implicitHeight: 22
    implicitWidth: row.implicitWidth + 18
    radius: 11
    color: tone === "accent" ? theme.t.accentSoft : tone === "success" ? theme.t.successSoft
         : tone === "warning" ? theme.t.warningSoft : tone === "danger" ? theme.t.dangerSoft
         : tone === "outline" ? "transparent" : theme.t.hover
    border.width: tone === "outline" ? 1 : 0
    border.color: theme.t.border
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 5
        Icon { visible: root.iconName !== ""; name: root.iconName; size: 12; color: root.fg; stroke: 2.2; anchors.verticalCenter: parent.verticalCenter }
        Text { text: root.text; color: root.fg; font.family: theme.t.fontUi; font.pixelSize: 11
               font.weight: root.strong ? Font.DemiBold : Font.Medium; anchors.verticalCenter: parent.verticalCenter }
    }
}
